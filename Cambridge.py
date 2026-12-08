"""
Scraper for the Cambridge Dictionary website.

This module deliberately has no Anki/Qt imports so that it can run (and be
tested) outside Anki and inside worker threads. Errors are raised as
CambridgeError; showing them to the user is the GUI's job.
"""

import copy
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
import re
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urljoin, urlparse
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup

from ._names import BASE_URL, CAMBRIDGE_API_BASE, USER_AGENT

REQUEST_TIMEOUT = 30  # seconds

# data-id values of the dictionary blocks we parse
DICTIONARY_IDS = ['cald4', 'cbed', 'cacd', 'cald4-us']

DICTIONARY_NAMES = {
    'dataset_cald4': "Cambridge Advanced Learner's Dictionary & Thesaurus",
    'dataset_cacd': 'Cambridge American English Dictionary',
    'dataset_cbed': 'Cambridge Business English Dictionary',
}


class CambridgeError(Exception):
    """A request to Cambridge Dictionary failed."""


def clean_cookie(text):
    """Normalise a pasted cookie: accepts 'Cookie: a=b; c=d', a full header block, extra whitespace."""
    text = (text or '').strip()
    for line in text.splitlines():
        if line.lower().startswith('cookie:'):
            text = line
            break
    if text.lower().startswith('cookie:'):
        text = text[len('cookie:'):]
    parts = [part.strip() for part in re.split(r'[;\r\n]', text)]
    return '; '.join(part for part in parts if '=' in part)


class wordlist_entry():
    """A single entry from a Cambridge wordlist."""

    def __init__(self):
        self.wordlist_id = None
        self.word_id = None
        self.senseId = ''
        self.word_url = ''
        self.definition = ''
        self.dictCode = ''
        self.headword = ''
        self.soundUKMp3 = ''
        self.soundUSMp3 = ''


class word_entry():
    """One definition (sense) of a word, i.e. one future Anki note."""

    def __init__(self):
        self.word_dictionary_id = ''
        self.word_dictionary = ''
        self.word_title = ''
        self.word_part_of_speech = ''
        self.word_pro_uk = ''
        self.word_pro_us = ''
        self.word_uk_media = ''
        self.word_us_media = ''
        self.word_image = ''
        self.word_general = ''
        self.word_specific = ''
        self.word_specific_gram = ''
        self.word_examples = []
        self.usage = ''
        self.senseId = ''


class CDDownloader():
    """
    Downloads word definitions and media files (audio, pictures) from
    Cambridge Dictionary, and reads/edits the user's wordlists.

    Media files are downloaded into temporary files; the caller moves them
    into Anki's media folder.
    """

    def __init__(self, cookie=''):
        self.url = urljoin(BASE_URL, 'dictionary/english/')
        self.cookie = cookie or ''
        self.user_url = ''
        self.word = ''
        self.word_data = []
        self.word_media = {}
        self.wordlist = []

    # ------------------------------------------------------------------
    # Word definitions
    # ------------------------------------------------------------------

    def get_word_defs(self):
        """Fill self.word_data from self.user_url (or self.word)."""
        word = self.word.replace("'", "-")
        if not word and not self.user_url:
            return

        self.word_data.clear()
        url = self.user_url or self.url + quote(word.encode('utf-8'))
        html_doc = self._open(url).read()
        word_soup = BeautifulSoup(html_doc, "html.parser")

        for tag_dictionary in word_soup.find_all(name='div', attrs={'class': 'pr dictionary',
                                                                    'data-id': DICTIONARY_IDS}):
            tag_dict_id = tag_dictionary.find(name='div', attrs={'class': 'cid'})
            dictionary_id = tag_dict_id.get('id', '') if tag_dict_id else ''

            # Different types of entries:
            #   pr entry-body__el - ordinary entry
            #   pr idiom-block - idiomatic expressions
            #   entry-body__el clrd js-share-holder - phrasal verbs
            for tag_entry in tag_dictionary.find_all(name='div', attrs={
                    'class': ['pr entry-body__el', 'pr idiom-block', 'entry-body__el clrd js-share-holder']}):
                self._parse_entry(tag_entry, dictionary_id)

        if not self.word and self.user_url:
            self.word = self.user_url.rstrip('/').split('/')[-1]

        # Learner's dictionary first, then American, then Business English (stable sort keeps page order)
        order = list(DICTIONARY_NAMES)
        self.word_data.sort(key=lambda x: order.index(x.word_dictionary_id)
                            if x.word_dictionary_id in order else len(order))

    def _parse_entry(self, tag_entry, dictionary_id):
        base = word_entry()
        base.word_dictionary_id = dictionary_id
        base.word_dictionary = DICTIONARY_NAMES.get(dictionary_id, '')

        cur_tag = tag_entry.find(name='div', attrs={'class': 'di-title'})
        if not cur_tag:
            return
        base.word_title = self._prettify_string(cur_tag.text)

        cur_tag = tag_entry.find(name='div', attrs={'class': 'posgram dpos-g hdib lmr-5'})
        if cur_tag:
            base.word_part_of_speech = self._prettify_string(cur_tag.text)

        base.word_pro_uk, base.word_uk_media = self._parse_pronunciation(tag_entry, 'uk')
        base.word_pro_us, base.word_us_media = self._parse_pronunciation(tag_entry, 'us')

        # Word's general meanings, like 'draw verb (PICTURE)'
        for html_l2_tag in tag_entry.find_all(name=['div', 'span'], attrs={
                'class': ['pos-body', 'idiom-body didiom-body', 'pv-body dpv-body']}):
            # Senses with a guide word header
            for html_pos_body in html_l2_tag.find_all(
                    attrs={'class': ['pr dsense', 'pr dsense ', 'sense-body dsense_b']}):
                tag_header = html_pos_body.find(attrs={'class': 'dsense_h'})
                if not tag_header:
                    continue
                general = self._prettify_string(tag_header.get_text())
                for html_meaning in html_pos_body.find_all(name="div", attrs={
                        'class': ['def-block ddef_block', 'def-block ddef_block ']}):
                    self._parse_definition(html_meaning, base, general)

            # Senses without a header
            for html_pos_body in html_l2_tag.find_all(name='div', attrs={'class': 'dsense-noh'}):
                for html_meaning in html_pos_body.find_all(name="div", attrs={'class': 'ddef_block'}):
                    self._parse_definition(html_meaning, base, '')

    def _parse_pronunciation(self, tag_entry, region):
        """Return (IPA text, temp file with audio) for region 'uk' or 'us'."""
        for tag in tag_entry.find_all('span', attrs={'class': 'dpron-i'}):
            if region not in tag.get('class', []):
                continue
            ipa = tag.find(name='span', attrs={'class': 'ipa'})
            ipa_text = self._prettify_string(ipa.text) if ipa else ''
            media = ''
            source = tag.find("source", attrs={'type': 'audio/mpeg'})
            if source and source.get('src'):
                media = self._get_media(source['src'])
            return (region.upper() + ' ' + ipa_text) if ipa_text else '', media
        return '', ''

    def _parse_definition(self, html_meaning, base, general):
        tag_meaning = html_meaning.find("div", attrs={'class': 'ddef_h'})
        if not tag_meaning:
            return
        entry = copy.deepcopy(base)
        entry.word_general = general
        entry.senseId = html_meaning.get('data-wl-senseid', '')

        tag_picture = html_meaning.find(name='amp-img', attrs={'class': 'dimg_i'})
        if tag_picture and tag_picture.get('src'):
            entry.word_image = self._get_media(tag_picture['src'])

        tag_gram = tag_meaning.find("span", attrs={'class': 'gram dgram'})
        entry.word_specific_gram = self._prettify_string(tag_gram.text if tag_gram else '')
        tag_usage = tag_meaning.find("span", attrs={'class': 'usage dusage'})
        if tag_usage:
            entry.usage = self._prettify_string(tag_usage.text)
        tag_def = tag_meaning.find("div", attrs={'class': 'def ddef_d db'})
        entry.word_specific = self._prettify_string(tag_def.text if tag_def else '')
        entry.word_examples = [self._prettify_string(tag.text)
                               for tag in html_meaning.find_all(name='div', attrs={'class': 'examp dexamp'})]
        self.word_data.append(entry)

    def find_word_by_wl_entry(self, wl_entry):
        wd_entries = [wd for wd in self.word_data if wd.senseId == wl_entry.senseId]
        if len(wd_entries) == 1:
            return wd_entries[0]
        return None

    # ------------------------------------------------------------------
    # Media
    # ------------------------------------------------------------------

    def _get_media(self, src):
        """Download a media file once per src; return temp file path or ''."""
        if src not in self.word_media:
            self.word_media[src] = self.get_tempfile_from_url(urljoin(BASE_URL, src)) or ''
        return self.word_media[src]

    def get_tempfile_from_url(self, url_in):
        """Download url_in into a temp file and return its path (None on failure)."""
        if not url_in:
            return None
        data = self.get_data_from_url(url_in)
        if data is None:
            return None
        # Strip the query string (e.g. '?version=6.0.84') from the extension
        extension = os.path.splitext(urlparse(url_in).path)[1]
        tfile = tempfile.NamedTemporaryFile(delete=False, prefix='anki_cambridge_', suffix=extension)
        tfile.write(data)
        tfile.close()
        return tfile.name

    def get_data_from_url(self, url_in):
        """Return raw data from url_in, or None if it can't be downloaded."""
        try:
            return self._open(url_in).read()
        except CambridgeError:
            return None

    # ------------------------------------------------------------------
    # Wordlists (need the user's cookie)
    # ------------------------------------------------------------------

    def fetch_wordlist_entries(self, wordlist_id):
        # https://dictionary.cambridge.org/plus/wordlist/21215803/entries/1/
        for page in range(1, 100):
            url = urljoin(BASE_URL, 'plus/wordlist/{}/entries/{}/'.format(wordlist_id, page))
            response = self._open(url, headers={'Accept': 'application/json'}, auth=True)
            word_list_json = json.loads(response.read())
            if not word_list_json:
                break
            for item in word_list_json:
                wl_entry = wordlist_entry()
                wl_entry.wordlist_id = item['wordlistId']
                wl_entry.word_id = item['id']
                wl_entry.senseId = item['senseId']
                wl_entry.word_url = item['entryUrl']
                wl_entry.definition = item.get('definition', '')
                wl_entry.soundUKMp3 = item.get('soundUKMp3', '')
                wl_entry.soundUSMp3 = item.get('soundUSMp3', '')
                wl_entry.dictCode = item.get('dictCode', '')
                wl_entry.headword = item.get('headword', '')
                self.wordlist.append(wl_entry)

    def fetch_my_wordlists(self):
        """The signed-in user's own wordlists: [{'id', 'name', 'count'}]."""
        wordlists, seen = [], set()
        for page in range(1, 50):
            url = urljoin(BASE_URL, 'plus/myWordlists/getWordlists?page={}'.format(page))
            body = self._open(url, headers={'Accept': 'application/json'}, auth=True).read().strip()
            if not body:
                if page == 1:
                    # What Cambridge answers when the cookie isn't (or no longer) valid
                    raise CambridgeError('Cambridge Dictionary says you are not signed in.')
                break
            try:
                items = json.loads(body)
            except ValueError:
                raise CambridgeError('Unexpected answer from Cambridge Dictionary while listing your wordlists '
                                     '(your sign-in may have expired).')
            new_items = [item for item in items if str(item.get('id')) not in seen]
            if not new_items:
                break
            for item in new_items:
                seen.add(str(item['id']))
                wordlists.append({'id': str(item['id']), 'name': (item.get('name') or '').strip() or str(item['id']),
                                  'count': item.get('count')})
        return wordlists

    def delete_word_from_wordlist(self, wl_entry):
        data = json.dumps({'id': wl_entry.word_id, 'wordlistId': wl_entry.wordlist_id}).encode('ascii')
        self._open(CAMBRIDGE_API_BASE + 'deleteWordlistEntry', data=data,
                   headers={'Content-Type': 'application/json'}, auth=True)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def clean_up(self):
        self.user_url = ''
        self.word = ''
        self.word_data.clear()
        self.word_media = {}
        self.wordlist.clear()

    def _open(self, url, data=None, headers=None, auth=False):
        req = Request(url, data=data)
        req.add_header('Accept-Language', 'en-US')
        req.add_header('User-Agent', USER_AGENT)
        for name, value in (headers or {}).items():
            req.add_header(name, value)
        if auth:
            if not self.cookie:
                raise CambridgeError('Not signed in to Cambridge Dictionary (no cookie in the add-on settings).')
            req.add_header('Cookie', self.cookie)
        try:
            return urlopen(req, timeout=REQUEST_TIMEOUT)
        except HTTPError as e:
            raise CambridgeError('HTTP Error {}: {} ({})'.format(e.code, e.reason, url)) from e
        except URLError as e:
            raise CambridgeError('{} ({})'.format(e.reason, url)) from e
        except OSError as e:  # timeouts, connection resets
            raise CambridgeError('{} ({})'.format(e, url)) from e

    @staticmethod
    def _prettify_string(in_str):
        if not in_str:
            return ''
        in_str = re.sub(r'\s+', ' ', in_str).strip()
        return re.sub(r':$', '', in_str).strip()


class WordlistDownload():
    """Outcome of downloading the words of a wordlist (see download_wordlist_words)."""

    def __init__(self):
        self.found = []        # (wordlist_entry, word_entry), in wordlist order
        self.unmatched = []    # wordlist entries with no single matching definition
        self.failed = []       # (wordlist_entry, exception)
        self.not_started = []  # wordlist entries skipped because the user stopped
        self.cancelled = False


_SKIPPED = object()


def download_wordlist_words(wl_entries, cookie='', stop=None, on_progress=None, workers=4):
    """Download the definitions of wordlist entries in parallel.

    A failing word doesn't stop the others: it is reported in result.failed.
    If stop (a threading.Event) gets set, words not yet started are skipped and
    reported in result.not_started. on_progress(done, total) is called from
    this (background) thread after each finished word.
    """
    result = WordlistDownload()
    wl_entries = list(wl_entries)
    total = len(wl_entries)

    def fetch_one(wl_entry):
        if stop is not None and stop.is_set():
            return _SKIPPED
        downloader = CDDownloader(cookie)
        downloader.user_url = wl_entry.word_url
        downloader.get_word_defs()
        return downloader.find_word_by_wl_entry(wl_entry)

    found, done = [], 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch_one, wl_entry): index for index, wl_entry in enumerate(wl_entries)}
        for future in as_completed(futures):
            index = futures[future]
            wl_entry = wl_entries[index]
            try:
                word = future.result()
            except Exception as e:  # one bad word must not abort the whole import
                result.failed.append((wl_entry, e))
            else:
                if word is _SKIPPED:
                    result.not_started.append(wl_entry)
                    continue
                if word is None:
                    result.unmatched.append(wl_entry)
                else:
                    found.append((index, wl_entry, word))
            done += 1
            if on_progress:
                on_progress(done, total)

    result.found = [(wl_entry, word) for _index, wl_entry, word in sorted(found, key=lambda item: item[0])]
    result.cancelled = bool(result.not_started)
    return result


def merge_wordlists(current, discovered):
    """Merge the user's wordlists found on Cambridge into the configured ones.

    Known lists keep their tick, new ones are added ticked, own lists that no
    longer exist are dropped, and lists added by link (e.g. community lists) stay.
    """
    known = {w['id']: w for w in current}
    merged = []
    for found in discovered:
        old = known.pop(found['id'], None)
        merged.append({'id': found['id'], 'name': found['name'], 'count': found.get('count'), 'mine': True,
                       'selected': old.get('selected', True) if old else True})
    merged.extend(w for w in current if w['id'] in known and not w.get('mine'))
    return merged
