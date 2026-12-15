"""Reading definitions, pictures and audio from a Cambridge page, and finding the page for a word."""
import io

import pytest

import cambridge_addon.Cambridge as C
from cambridge_addon.pictures import match_sense, shared_audio

B = 'https://dictionary.cambridge.org'
WORD_PAGE = B + '/dictionary/english/'
SEARCH = B + '/search/direct/?datasetsearch=english&q='

PAGE = b'''<html><body><div class="pr dictionary" data-id="cald4">
<div class="pr entry-body__el"><div class="pos-header"><div class="di-title">record</div>
 <span class="uk dpron-i"><audio><source type="audio/mpeg" src="/media/english/uk_pron/rec_noun.mp3"></audio><span class="ipa">rek</span></span>
 <span class="us dpron-i"><audio><source type="audio/mpeg" src="/media/english/us_pron/rec_noun.mp3"></audio></span></div>
<div class="pos-body"><div class="pr dsense"><h3 class="dsense_h">KEEP</h3>
 <div class="def-block ddef_block " data-wl-senseid="ID_R1">
  <div class="ddef_h"><div class="def ddef_d db">a piece of  information
   kept: </div></div>
  <div class="dimg"><amp-img class="dimg_i hp" src="/images/thumb/record.jpg?version=6"></amp-img></div>
 </div></div></div></div>
<div class="pr entry-body__el"><div class="pos-header"><div class="di-title">record</div>
 <span class="uk dpron-i"><audio><source type="audio/mpeg" src="/media/english/uk_pron/rec_verb.mp3"></audio></span></div>
<div class="pos-body"><div class="pr dsense"><h3 class="dsense_h">STORE</h3>
 <div class="def-block ddef_block" data-wl-senseid="ID_R2">
  <div class="ddef_h"><div class="def ddef_d db">to store sounds</div></div>
 </div></div></div></div></div></body></html>'''

SENSES = [
    {'sense_id': 'ID_R1', 'definition': 'a piece of information kept:',
     'picture': B + '/images/thumb/record.jpg?version=6',
     'uk': B + '/media/english/uk_pron/rec_noun.mp3', 'us': B + '/media/english/us_pron/rec_noun.mp3'},
    {'sense_id': 'ID_R2', 'definition': 'to store sounds', 'picture': '',
     'uk': B + '/media/english/uk_pron/rec_verb.mp3', 'us': ''},
]


def test_parse_senses():
    assert C.parse_senses(PAGE) == SENSES
    assert C.parse_senses(b'<html></html>') == []


def test_match_sense_by_text_or_id():
    assert match_sense(SENSES, 'A piece of information kept')['sense_id'] == 'ID_R1'
    assert match_sense(SENSES, 'x', 'ID_R2')['sense_id'] == 'ID_R2'
    assert match_sense(SENSES, 'to store sounds<br><i>записывать</i>')['sense_id'] == 'ID_R2'
    assert match_sense(SENSES, 'nothing') is None and match_sense(SENSES, '') is None


def test_shared_audio_only_when_every_entry_sounds_the_same():
    assert shared_audio(SENSES) is None  # noun and verb differ
    assert shared_audio([dict(s, uk='U', us='S') for s in SENSES]) == ('U', 'S')
    assert shared_audio([dict(s, uk='', us='') for s in SENSES]) is None


def test_word_slug():
    assert C.word_slug('walk on eggs/eggshells') == 'walk-on-eggs-eggshells'
    assert C.word_slug('pull (sb/sth) out') == 'pull-sb-sth-out'
    assert C.word_slug("o'clock") == 'o-clock' and C.word_slug('  ') == ''


def downloader(pages):
    """A downloader whose requests are answered from pages (url -> bytes); others fail with 404."""
    seen = []
    d = C.CDDownloader()

    def fake_open(url, *args, **kwargs):
        seen.append(url)
        if url not in pages:
            raise C.CambridgeError('HTTP Error 404')
        return io.BytesIO(pages[url])
    d._open = fake_open
    return d, seen


def test_plain_word_one_request_exact():
    d, seen = downloader({WORD_PAGE + 'record': PAGE})
    assert d.fetch_senses('Record') == (SENSES, True)
    assert seen == [WORD_PAGE + 'record']


def test_plain_word_that_fails_is_not_searched():
    d, seen = downloader({})
    with pytest.raises(C.CambridgeError):
        d.fetch_senses('zzz')
    assert seen == [WORD_PAGE + 'zzz']


def test_phrase_falls_back_to_search_not_exact():
    d, seen = downloader({SEARCH + 'walk+on+eggs%2Feggshells': PAGE})
    assert d.fetch_senses('walk on eggs/eggshells') == (SENSES, False)
    assert seen == [WORD_PAGE + 'walk-on-eggs-eggshells', SEARCH + 'walk+on+eggs%2Feggshells']


def test_phrase_whose_page_works_is_exact():
    d, seen = downloader({WORD_PAGE + 'pull-sb-sth-out': PAGE})
    assert d.fetch_senses('pull (sb/sth) out') == (SENSES, True) and len(seen) == 1


def test_phrase_page_without_definitions_falls_back_to_search():
    d, _ = downloader({WORD_PAGE + 'in-by-fits-and-starts': b'<html></html>',
                       SEARCH + 'in%2Fby+fits+and+starts': PAGE})
    assert d.fetch_senses('in/by fits and starts') == (SENSES, False)


def test_phrase_where_both_fail():
    d, _ = downloader({})
    with pytest.raises(C.CambridgeError):
        d.fetch_senses('a tough/hard nut')
    assert d.fetch_senses(' ') == ([], True)
