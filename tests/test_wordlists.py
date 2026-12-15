"""Cambridge wordlists: finding the user's lists, staying on the signed-in server, downloading words."""
import io
import itertools
import json
import random
import threading
import time

import pytest

import cambridge_addon.Cambridge as C


# -- Finding the user's wordlists --------------------------------------------

def fake_pages(pages, repeat_last=False):
    """Answer ?page=N with pages[N] (a list as JSON, or raw bytes); afterwards [] or the last page."""
    calls = []

    def _open(self, url, data=None, headers=None, auth=False):
        assert auth and self.cookie, 'must send the cookie'
        page = int(url.rsplit('=', 1)[1])
        calls.append(page)
        if page < len(pages):
            body = pages[page]
        elif repeat_last:
            body = pages[-1]
        else:
            body = b'[]'
        return io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())
    return _open, calls


def test_wordlists_are_read_page_by_page(monkeypatch):
    _open, calls = fake_pages([[{'id': 1, 'name': 'Phrasal verbs', 'count': 120}, {'id': 2, 'name': '', 'count': 0}],
                               [{'id': 3, 'name': 'Work', 'count': None}]])
    monkeypatch.setattr(C.CDDownloader, '_open', _open)
    assert C.CDDownloader('a=b').fetch_my_wordlists() == [
        {'id': '1', 'name': 'Phrasal verbs', 'count': 120}, {'id': '2', 'name': '2', 'count': 0},
        {'id': '3', 'name': 'Work', 'count': None}]
    assert calls == [0, 0, 1, 2]


def test_server_ignoring_the_page_number_stops_without_duplicates(monkeypatch):
    _open, calls = fake_pages([[{'id': 7, 'name': 'A'}]], repeat_last=True)
    monkeypatch.setattr(C.CDDownloader, '_open', _open)
    assert [w['id'] for w in C.CDDownloader('a=b').fetch_my_wordlists()] == ['7']
    assert calls == [0, 0, 1]


@pytest.mark.parametrize('body', [b'', b'<html>login</html>'], ids=['signed out', 'html page'])
def test_unusable_answer_is_an_error(monkeypatch, body):
    _open, _ = fake_pages([body])
    monkeypatch.setattr(C.CDDownloader, '_open', _open)
    with pytest.raises(C.CambridgeError):
        C.CDDownloader('a=b').fetch_my_wordlists()


def test_no_cookie_is_an_error_before_any_request(monkeypatch):
    def no_network(*args, **kwargs):
        raise AssertionError('no request expected')
    monkeypatch.setattr(C, 'urlopen', no_network)  # the real _open runs, the network is blocked
    with pytest.raises(C.CambridgeError):
        C.CDDownloader('').fetch_my_wordlists()


def test_merge_keeps_ticks_and_manual_lists():
    current = [{'id': '1', 'name': 'Old name', 'count': 5, 'mine': True, 'selected': False},
               {'id': '9', 'name': 'Gone', 'count': 1, 'mine': True, 'selected': True},
               {'id': '555', 'name': '555', 'count': None, 'mine': False, 'selected': True}]
    found = [{'id': '1', 'name': 'Phrasal verbs', 'count': 120}, {'id': '3', 'name': 'Work', 'count': 4}]
    assert C.merge_wordlists(current, found) == [
        {'id': '1', 'name': 'Phrasal verbs', 'count': 120, 'mine': True, 'selected': False},
        {'id': '3', 'name': 'Work', 'count': 4, 'mine': True, 'selected': True},
        {'id': '555', 'name': '555', 'count': None, 'mine': False, 'selected': True}]
    # a list added by link that turns out to be the user's own becomes 'mine' and keeps its tick
    merged = C.merge_wordlists([{'id': '3', 'name': '3', 'count': None, 'mine': False, 'selected': False}], found)
    assert merged[1] == {'id': '3', 'name': 'Work', 'count': 4, 'mine': True, 'selected': False}
    assert len(merged) == 2


# -- Staying on the server that holds the session -------------------------------

def test_cookie_helpers():
    assert C.cookie_without('a=1; __cflb=x; b=2', '__cflb') == 'a=1; b=2'
    assert C.cookie_with('a=1; __cflb=old', '__cflb', 'new') == 'a=1; __cflb=new'
    assert C.cookie_with('', '__cflb', 'n') == '__cflb=n'


class Resp(io.BytesIO):
    def __init__(self, body, server):
        super().__init__(body)

        class Headers:
            def get_all(_self, name):
                return ['__cflb=' + server + '; HttpOnly; Path=/'] if name == 'Set-Cookie' else None
        self.headers = Headers()


def cluster(session_on, picks):
    """Load balancer stand-in: honours __cflb, otherwise sends to the next server in picks."""
    seen = []
    picks = iter(picks)

    def _open(self, url, data=None, headers=None, auth=False):
        cookies = dict(p.split('=', 1) for p in self.cookie.split('; ') if '=' in p)
        server = cookies.get('__cflb') or next(picks)
        seen.append((url.rsplit('/', 1)[-1], server))
        signed_in = server == session_on
        if 'getWordlists' in url:
            page = int(url.rsplit('=', 1)[1])
            if signed_in and page == 0:
                body = json.dumps([{'id': 5, 'name': 'cald', 'count': 38}]).encode()
            else:
                body = b'[]' if signed_in else b''
        else:
            body = b'[]'
        return Resp(body, server)
    return _open, seen


def test_retries_until_the_session_server_then_stays(monkeypatch):
    _open, seen = cluster('A', ['B', 'B', 'A'])
    monkeypatch.setattr(C.CDDownloader, '_open', _open)
    d = C.CDDownloader('JSESSIONID=s; username=X')
    assert [w['name'] for w in d.fetch_my_wordlists()] == ['cald']
    assert '__cflb=A' in d.cookie and d.cookie.count('__cflb') == 1
    assert all(server == 'A' for _, server in seen[3:])
    d.delete_word_from_wordlist(type('E', (), {'word_id': 1, 'wordlist_id': 5})())
    assert seen[-1][1] == 'A'


def test_stale_balancer_cookie_is_replaced(monkeypatch):
    _open, _ = cluster('A', ['B', 'A'])
    monkeypatch.setattr(C.CDDownloader, '_open', _open)
    d = C.CDDownloader('JSESSIONID=s; __cflb=B')
    d.ensure_session()
    assert '__cflb=A' in d.cookie and '__cflb=B' not in d.cookie


def test_signed_out_gives_up_after_session_tries(monkeypatch):
    _open, seen = cluster('nowhere', itertools.cycle(['A', 'B']))
    monkeypatch.setattr(C.CDDownloader, '_open', _open)
    with pytest.raises(C.CambridgeError):
        C.CDDownloader('JSESSIONID=old').fetch_my_wordlists()
    assert len(seen) == C.SESSION_TRIES


# -- Downloading the words of a wordlist ---------------------------------------

def entries(n):
    out = []
    for i in range(n):
        e = C.wordlist_entry()
        e.word_url, e.senseId, e.headword = 'u/%d' % i, 's%d' % i, 'w%d' % i
        out.append(e)
    return out


def number(entry):
    return int(entry.word_url.split('/')[-1])


def numbers(items):
    return sorted(number(e) for e in items)


@pytest.fixture
def flaky_cambridge(monkeypatch):
    """Word pages that take a little time; some fail, some have a different sense."""
    def fake_get(self):
        i = int(self.user_url.split('/')[-1])
        time.sleep(random.uniform(0.005, 0.03))
        if i % 7 == 3:
            raise C.CambridgeError('HTTP Error 503: Service Unavailable (%s)' % self.user_url)
        if i % 11 == 5:
            raise ValueError('unexpected parse problem')
        w = C.word_entry()
        w.senseId = 's%d' % i if i % 9 != 8 else 'other'
        w.word_title = 'w%d' % i
        self.word_data = [w]
    monkeypatch.setattr(C.CDDownloader, 'get_word_defs', fake_get)


def test_every_word_ends_up_in_one_bucket_in_order(flaky_cambridge):
    progress = []
    r = C.download_wordlist_words(entries(40), on_progress=lambda done, total: progress.append((done, total)))
    found = [wl for wl, _ in r.found]
    failed = [wl for wl, _ in r.failed]
    assert sorted(numbers(found) + numbers(failed) + numbers(r.unmatched)) == list(range(40))
    assert [number(e) for e in found] == numbers(found), 'found words keep the wordlist order'
    assert not r.cancelled and not r.not_started
    assert progress[-1] == (40, 40) and len(progress) == 40
    assert all(isinstance(e, (C.CambridgeError, ValueError)) for _, e in r.failed)


def test_stop_keeps_what_was_downloaded(flaky_cambridge):
    stop = threading.Event()

    def on_progress(done, total):
        if done == 10:
            stop.set()
    r = C.download_wordlist_words(entries(200), stop=stop, on_progress=on_progress)
    found = [wl for wl, _ in r.found]
    failed = [wl for wl, _ in r.failed]
    assert sorted(numbers(found) + numbers(failed) + numbers(r.unmatched) + numbers(r.not_started)) == \
        list(range(200))
    assert r.cancelled and len(r.not_started) > 150


def test_network_down_reports_every_word_as_failed(monkeypatch):
    def fail(self):
        raise C.CambridgeError('timed out')
    monkeypatch.setattr(C.CDDownloader, 'get_word_defs', fail)
    r = C.download_wordlist_words(entries(12))
    assert len(r.failed) == 12 and not r.found


def test_empty_wordlist():
    r = C.download_wordlist_words([])
    assert not (r.found or r.failed or r.unmatched or r.not_started)
