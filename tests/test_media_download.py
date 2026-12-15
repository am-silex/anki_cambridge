"""Settings > Pictures & audio > Download missing pictures and audio, against a fake collection.

Cambridge is faked (FakeDownloader) and the remembered-words file goes to a temporary
folder (the addon_dir fixture), so nothing real is read or changed.
"""
import os

import pytest

import aqt.utils
from anki.errors import NotFoundError
from aqt import mw

import cambridge_addon.utils as U

JPG = b'\xff\xd8\xff\xe0' + b'x' * 20
MP3 = b'ID3\x04' + b'y' * 20


class Note(dict):
    def __init__(self, note_id, **fields):
        super().__init__(Word='', Definition='', Picture='', Audio='[sound:old.mp3] ', CambridgeID='')
        self.update(fields)
        self.id = note_id


class Collection:
    def __init__(self, notes):
        self.notes = {n.id: n for n in notes}
        self.saved, self.updated, self.undo = {}, [], []
        col = self

        class Media:
            def write_data(self, name, data):
                base, ext = os.path.splitext(name)
                i, unique = 0, name
                while unique in col.saved:
                    i += 1
                    unique = '{}-{}{}'.format(base, i, ext)
                col.saved[unique] = data
                return unique
        self.media = Media()

    def find_notes(self, query):
        assert query.startswith('"note:Cambridge Dictionary" '), query
        notes = self.notes.values()
        if query.endswith('"Picture:*//*"'):
            return [n.id for n in notes if '//' in n['Picture']]
        if query.endswith(' (Picture: OR Audio:)'):
            return [n.id for n in notes if n['Picture'] == '' or n['Audio'] == '']
        assert query.endswith(' Picture:'), query
        return [n.id for n in notes if n['Picture'] == '']

    def get_note(self, note_id):
        if note_id not in self.notes:
            raise NotFoundError()
        return self.notes[note_id]

    def update_notes(self, notes):
        self.updated += [n.id for n in notes]

    def add_custom_undo_entry(self, name):
        self.undo.append(name)
        return 7

    def merge_undo_entries(self, pos):
        return 'changes'


def sense(sense_id, definition, picture='', uk='', us=''):
    return {'sense_id': sense_id, 'definition': definition, 'picture': picture, 'uk': uk, 'us': us}


@pytest.fixture
def cambridge(monkeypatch):
    """Fake Cambridge: word -> senses. Returns (pages, calls); tests may add pages."""
    pages = {
        'hummock': [sense('ID_H1', 'a small hill:', 'https://c/hummock.jpg', 'https://c/uk/hum.mp3',
                          'https://c/us/hum.mp3')],
        'dog': [sense('ID_D1', 'a common animal', 'https://c/dog.jpg', 'https://c/uk/dog.mp3', 'https://c/us/dog.mp3'),
                sense('ID_D2', 'a bad man', 'https://c/notapic.jpg', 'https://c/uk/dog.mp3', 'https://c/us/dog.mp3')],
        'record': [sense('ID_R1', 'information', '', 'https://c/uk/rn.mp3'),
                   sense('ID_R2', 'to store', '', 'https://c/uk/rv.mp3')],
        'cat': [sense('ID_C1', 'an animal', '', 'https://c/uk/broken.mp3')],
    }
    calls = []

    class FakeDownloader:
        def fetch_senses(self, word):
            calls.append(('page', word))
            if word not in pages:
                raise U.CambridgeError('HTTP Error 500')
            return pages[word], '/' not in word  # phrases with / come from search: not exact

        def get_data_from_url(self, url):
            calls.append(('get', url))
            if 'notapic' in url or 'broken' in url:
                return b'<html>error</html>'
            return MP3 if url.endswith('.mp3') else JPG

    monkeypatch.setattr(U, 'CDDownloader', FakeDownloader)
    return pages, calls


@pytest.fixture
def run(addon_dir, cambridge):
    _, calls = cambridge

    def run(notes, uk=True, us=True, cancel_after=None, recheck=False):
        mw.addonManager.stored = {'pronunciation_uk': uk, 'pronunciation_us': us}
        mw.col = Collection(notes)
        calls.clear()
        aqt.utils.shown.clear()
        mw.progress.updates, mw.progress.cancel_after = [], cancel_after
        done = []
        U.download_missing_media(None, recheck=recheck, on_done=lambda: done.append(1))
        assert done == [1]
        return mw.col, aqt.utils.shown[-1]
    return run


def test_mixed_collection(run, cambridge):
    _, calls = cambridge
    col, text = run([
        Note(1, Word='hummock', Definition='A small hill', Audio=''),                      # picture + both audio
        Note(2, Word='dog', Definition='whatever', CambridgeID='ID_D1'),                  # picture only (has audio)
        Note(3, Word='dog', Definition='a bad man', Audio=''),                            # picture broken, audio ok
        Note(4, Word='record', Definition='changed text', Picture='<img src="r.jpg">', Audio=''),  # no match
        Note(5, Word='zzz', Definition='x', Audio=''),                                    # page fails
        Note(6, Word='hummock', Picture='<img alt="see https://t.co/x" src="paste-1.jpg">'),  # untouched
        Note(7, Word='old', Picture='<img alt="o" src="https://web/old.png">'),            # stored web link
        Note(8, Word='cat', Definition='an animal', Picture='<img src="c.jpg">', Audio=''),  # audio broken
        Note(9, Word='record', Definition='to store', Picture='<img src="r.jpg">', Audio=''),  # audio by text
    ])
    n = col.notes
    assert n[1]['Picture'] == '<img src="hummock.jpg">'
    assert n[1]['Audio'] == '[sound:hummock.mp3] [sound:hummock-1.mp3] '
    assert n[2]['Picture'] == '<img src="dog.jpg">' and n[2]['Audio'] == '[sound:old.mp3] '
    assert n[3]['Picture'] == '' and n[3]['Audio'].count('[sound:') == 2
    assert n[4]['Audio'] == '' and n[5]['Audio'] == '' and n[8]['Audio'] == ''
    assert n[6]['Picture'] == '<img alt="see https://t.co/x" src="paste-1.jpg">'
    assert n[7]['Picture'] == '<img alt="o" src="old.jpg">'
    assert n[9]['Audio'] == '[sound:record.mp3] '
    assert sorted(col.updated) == [1, 2, 3, 7, 9]
    assert col.undo == ['Download missing pictures and audio']
    assert calls.count(('get', 'https://c/uk/dog.mp3')) == 1  # one download per word page
    assert 'Added pictures to 2 notes and audio to 3 notes.' in text
    assert 'Checked 4 of 5 words' in text
    assert 'no picture for 0 notes, no audio for 1 note' in text
    assert 'pictures for 1 note, audio for 1 note' in text  # 3: broken picture, 8: broken audio
    assert 'page for 1 word: zzz' in text and 'web links: 1 note' in text and 'Undo' in text


def test_only_uk_pronunciation(run, cambridge):
    _, calls = cambridge
    col, _ = run([Note(1, Word='hummock', Definition='a small hill', Picture='<img src="h.jpg">', Audio='')],
                 us=False)
    assert col.notes[1]['Audio'] == '[sound:hummock.mp3] '
    assert ('get', 'https://c/us/hum.mp3') not in calls


def test_no_pronunciation_ticked_skips_audio(run, cambridge):
    _, calls = cambridge
    col, text = run([Note(1, Word='hummock', Definition='a small hill', Picture='<img src="h.jpg">', Audio='')],
                    uk=False, us=False)
    assert col.updated == [] and calls == [] and 'Audio was skipped' in text


def test_shared_pronunciation_when_definition_does_not_match(run, cambridge):
    pages, _ = cambridge
    pages['same'] = [sense('A', 'one', '', 'https://c/uk/same.mp3'), sense('B', 'two', '', 'https://c/uk/same.mp3')]
    col, _ = run([Note(1, Word='same', Definition='three', Picture='<img src="s.jpg">', Audio='')])
    assert col.notes[1]['Audio'] == '[sound:same.mp3] '


def test_search_page_is_not_trusted_for_shared_pronunciation(run, cambridge):
    pages, _ = cambridge
    pages['go/come'] = [sense('A', 'one', '', 'https://c/uk/same.mp3'), sense('B', 'two', '', 'https://c/uk/same.mp3')]
    col, _ = run([Note(1, Word='go/come', Definition='three', Picture='<img src="s.jpg">', Audio=''),
                  Note(2, Word='go/come', Definition='two', Picture='<img src="s.jpg">', Audio='')])
    assert col.notes[1]['Audio'] == ''
    assert col.notes[2]['Audio'] == '[sound:gocome.mp3] '


def many_words(pages):
    words = ['w%d' % i for i in range(40)]
    for w in words:
        pages[w] = [sense('', 'd', 'https://c/%s.jpg' % w)]
    return [Note(i, Word=w, Definition='d') for i, w in enumerate(words)]


def test_esc_stops_early_and_remembers_only_checked_words(run, cambridge):
    pages, _ = cambridge
    col, text = run(many_words(pages), cancel_after=3)
    assert 0 < sum(1 for n in col.notes.values() if n['Picture']) < 40
    assert 'Stopped early' in text
    assert 0 < len(U.checked_media_words()) < 40


def test_checked_words_are_skipped_next_time(run, cambridge, addon_dir):
    pages, calls = cambridge
    pages['zz'] = [sense('Z', 'zed', 'https://c/zz.jpg')]

    def notes():
        return [Note(1, Word='hummock', Definition='nothing', Audio='x'),  # checked, nothing found
                Note(2, Word='zzz', Definition='x'),                       # page fails: not remembered
                Note(3, Word='zz', Definition='other')]                    # checked, no match
    run(notes())
    assert U.checked_media_words() == {'hummock', 'zz'}
    assert os.path.exists(os.path.join(str(addon_dir), 'user_files', 'media_checked.json'))

    _, text = run(notes())
    assert [c for c in calls if c[0] == 'page'] == [('page', 'zzz')]
    assert 'Skipped 2 words already checked before' in text and 'Checked 0 of 1 word' in text

    _, text = run(notes(), recheck=True)
    assert sorted(c[1] for c in calls if c[0] == 'page') == ['hummock', 'zz', 'zzz'] and 'Skipped' not in text
