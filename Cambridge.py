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
from urllib.parse import quote, quote_plus, unquote_plus, urljoin, urlparse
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

# Dictionaries to look words up in (the 'dictionaries' setting). The English page
# holds three dictionaries, chosen separately as 'english/<code>'; every other
# Cambridge dictionary has its own page, chosen by its path ('learner-english',
# 'english-russian', ...).
ENGLISH_PAGE = 'english'
ENGLISH_SECTIONS = ['english/' + key[len('dataset_'):] for key in DICTIONARY_NAMES]
DEFAULT_DICTIONARIES = list(ENGLISH_SECTIONS)
# Shown first in the list of dictionaries, in this order; the rest alphabetically
_FIRST_PAGES = ['learner-english', 'essential-british-english', 'essential-american-english']

# Entry blocks on dictionary pages:
#   pr entry-body__el - ordinary entry
#   pr idiom-block - idiomatic expressions
#   entry-body__el clrd js-share-holder - phrasal verbs
ENTRY_CLASSES = ['pr entry-body__el', 'pr idiom-block', 'entry-body__el clrd js-share-holder']


def page_of(dictionary):
    """'english/cald4' -> 'english'; 'english-russian' -> 'english-russian'."""
    return dictionary.split('/', 1)[0]


def page_of_url(url):
    """'https://dictionary.cambridge.org/dictionary/english-russian/bank' -> 'english-russian'."""
    match = re.search(r'/dictionary/([a-z-]+)/', urlparse(url).path + '/')
    return match.group(1) if match else ENGLISH_PAGE


def _entry_audio(entry, region):
    """Address of an entry's UK or US recording ('' if none), as Add Word picks it."""
    for tag in entry.find_all('span', attrs={'class': 'dpron-i'}):
        if region not in tag.get('class', []):
            continue
        source = tag.find('source', attrs={'type': 'audio/mpeg'})
        return urljoin(BASE_URL, source['src']) if source and source.get('src') else ''
    return ''


def word_slug(word):
    """The address part of a Cambridge page: "pull (sb/sth) out" -> "pull-sb-sth-out"."""
    return re.sub(r'[^\w]+', '-', word.strip().lower()).strip('-')


def parse_senses(html_doc):
    """The definitions on a dictionary page with their picture and their entry's audio.

    [{'sense_id', 'definition', 'picture', 'uk', 'us'}]; a missing picture or
    recording is ''. See CDDownloader.fetch_senses.
    """
    soup = BeautifulSoup(html_doc, 'html.parser')
    senses = []
    audio = {}  # entry -> (uk, us), each entry read once
    for block in soup.find_all('div', class_='ddef_block'):
        entry = block.find_parent(lambda tag: ' '.join(tag.get('class', [])) in ENTRY_CLASSES)
        if entry is not None and id(entry) not in audio:
            audio[id(entry)] = (_entry_audio(entry, 'uk'), _entry_audio(entry, 'us'))
        uk, us = audio.get(id(entry), ('', '')) if entry is not None else ('', '')
        image = block.find(name='amp-img', class_='dimg_i')
        definition = block.find('div', class_='ddef_d')
        senses.append({'sense_id': block.get('data-wl-senseid', ''),
                       'definition': re.sub(r'\s+', ' ', definition.get_text()).strip() if definition else '',
                       'picture': urljoin(BASE_URL, image['src']) if image and image.get('src') else '',
                       'uk': uk, 'us': us})
    return senses


def parse_dictionary_list(html_doc):
    """The dictionaries listed on Cambridge's /dictionary/ page: [{'id', 'name'}].

    The English page's three dictionaries come first, as separate entries.
    """
    soup = BeautifulSoup(html_doc, 'html.parser')
    names = {}
    for link in soup.find_all('a', href=re.compile(r'^(https://dictionary\.cambridge\.org)?/dictionary/[a-z-]+/$')):
        page = re.search(r'/dictionary/([a-z-]+)/$', link['href']).group(1)
        name = re.sub(r'\s+', ' ', link.get_text(' ', strip=True))
        if page not in names and name:
            names[page] = name
    if not names:
        raise CambridgeError('Unexpected answer from Cambridge Dictionary while listing its dictionaries.')
    names.pop(ENGLISH_PAGE, None)
    result = [{'id': section, 'name': 'English: ' + DICTIONARY_NAMES['dataset_' + section.split('/', 1)[1]]}
              for section in ENGLISH_SECTIONS]
    first = [page for page in _FIRST_PAGES if page in names]
    rest = sorted((page for page in names if page not in first), key=lambda page: names[page].lower())
    return result + [{'id': page, 'name': names[page]} for page in first + rest]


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


def cookie_username(cookie):
    """The profile name Cambridge keeps in its 'username' cookie ('' if absent)."""
    for part in clean_cookie(cookie).split(';'):
        name, _, value = part.strip().partition('=')
        if name == 'username':
            return unquote_plus(value.strip('"')).strip()
    return ''


# Cloudflare's load-balancer cookie: it routes requests to the server that holds
# the user's session. Without it about half of the signed-in requests land on a
# server that doesn't know the session and are answered as if signed out.
BALANCER_COOKIE = '__cflb'
SESSION_TRIES = 12


def cookie_without(cookie, name):
    return '; '.join(part for part in clean_cookie(cookie).split('; ')
                     if part and part.partition('=')[0] != name)


def cookie_with(cookie, name, value):
    return '; '.join(part for part in [cookie_without(cookie, name), '{}={}'.format(name, value)] if part)


def _set_cookie_value(response, name):
    headers = getattr(response, 'headers', None)
    for header in (headers.get_all('Set-Cookie') or []) if headers is not None else []:
        cookie_name, _, rest = header.partition('=')
        if cookie_name.strip() == name:
            return rest.split(';', 1)[0].strip()
    return ''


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
        self.word_translation = ''  # bilingual dictionaries only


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
        self._session_checked = False
        self.user_url = ''
        self.word = ''
        self.word_data = []
        self.word_media = {}
        self.wordlist = []

    # ------------------------------------------------------------------
    # Word definitions
    # ------------------------------------------------------------------

    def fetch_dictionary_list(self):
        """All Cambridge dictionaries a word can be looked up in: [{'id', 'name'}]."""
        return parse_dictionary_list(self._open(urljoin(BASE_URL, 'dictionary/')).read())

    def get_word_defs(self, dictionaries=None, names=None):
        """Fill self.word_data from self.user_url, or look self.word up in dictionaries.

        dictionaries: the 'dictionaries' setting (default: the three dictionaries
        of the English page). names: {page path: display name} for the other
        dictionaries' pages. With several dictionaries, one that fails is
        skipped as long as another one answers.
        """
        word = self.word.replace("'", "-")
        if not word and not self.user_url:
            return
        self.word_data.clear()

        if self.user_url:
            self._parse_page(self._open(self.user_url).read(), page_of_url(self.user_url), names or {})
            self.word = self.word or self.user_url.rstrip('/').split('/')[-1]
            self._sort_english()
            return

        dictionaries = list(dictionaries or DEFAULT_DICTIONARIES)
        pages = []
        for dictionary in dictionaries:
            if page_of(dictionary) not in pages:
                pages.append(page_of(dictionary))
        errors = []
        for page in pages:
            url = urljoin(BASE_URL, 'dictionary/{}/{}'.format(page, quote(word.encode('utf-8'))))
            try:
                html_doc = self._open(url).read()
            except CambridgeError as e:
                errors.append(e)
                continue
            start = len(self.word_data)
            self._parse_page(html_doc, page, names or {})
            if page == ENGLISH_PAGE:
                wanted = {'dataset_' + d.split('/', 1)[1] for d in dictionaries if '/' in d}
                self.word_data[start:] = [e for e in self.word_data[start:]
                                          if e.word_dictionary_id not in DICTIONARY_NAMES
                                          or e.word_dictionary_id in wanted]
        if errors and len(errors) == len(pages):
            raise errors[0]
        self._sort_english()

    def _sort_english(self):
        # English page: Learner's dictionary first, then American, then Business
        # English. Other dictionaries keep their place (the sort is stable).
        order = list(DICTIONARY_NAMES)
        self.word_data.sort(key=lambda x: order.index(x.word_dictionary_id)
                            if x.word_dictionary_id in order else len(order))

    def _parse_page(self, html_doc, page, names):
        word_soup = BeautifulSoup(html_doc, "html.parser")
        found = False
        # The English page: several dictionaries, each in its own block
        for tag_dictionary in word_soup.find_all(name='div', attrs={'class': 'pr dictionary',
                                                                    'data-id': DICTIONARY_IDS}):
            found = True
            tag_dict_id = tag_dictionary.find(name='div', attrs={'class': 'cid'})
            dictionary_id = tag_dict_id.get('id', '') if tag_dict_id else ''
            for tag_entry in tag_dictionary.find_all(name='div', attrs={'class': ENTRY_CLASSES}):
                self._parse_entry(tag_entry, dictionary_id)
        if found:
            return
        # Other dictionaries: usually one per page (bilingual pages may add a
        # second). Most use the same entry blocks; the 'Password' bilingual
        # dictionaries (e.g. English-German) use 'kdic' blocks.
        def is_entry(tag):
            if tag.name != 'div':
                return False
            classes = tag.get('class') or []
            if ' '.join(classes) in ENTRY_CLASSES:
                return True
            # A 'kdic' block counts unless it holds ordinary entry blocks itself
            return 'kdic' in classes and not tag.find(name='div', attrs={'class': ENTRY_CLASSES})

        for tag_entry in word_soup.find_all(is_entry):
            tag_dict_id = tag_entry.find_previous(name='div', attrs={'class': 'cid'})
            dictionary_id = tag_dict_id.get('id', '') if tag_dict_id else ''
            self._parse_entry(tag_entry, dictionary_id, names.get(page, ''))

    def _parse_entry(self, tag_entry, dictionary_id, dictionary_name=''):
        base = word_entry()
        base.word_dictionary_id = dictionary_id
        base.word_dictionary = DICTIONARY_NAMES.get(dictionary_id, '') or dictionary_name

        cur_tag = tag_entry.find(attrs={'class': 'di-title'})
        if not cur_tag:
            return
        base.word_title = self._prettify_string(cur_tag.text)

        cur_tag = tag_entry.find(name='div', attrs={'class': 'posgram dpos-g hdib lmr-5'}) or \
            tag_entry.find(attrs={'class': 'dpos'})
        if cur_tag:
            base.word_part_of_speech = self._prettify_string(cur_tag.text)

        base.word_pro_uk, base.word_uk_media = self._parse_pronunciation(tag_entry, 'uk')
        base.word_pro_us, base.word_us_media = self._parse_pronunciation(tag_entry, 'us')

        # Word's general meanings, like 'draw verb (PICTURE)'
        for html_l2_tag in tag_entry.find_all(name=['div', 'span'], attrs={
                'class': ['pos-body', 'idiom-body didiom-body', 'pv-body dpv-body']}):
            # Senses with a guide word header
            for html_pos_body in html_l2_tag.find_all(
                    attrs={'class': ['pr dsense', 'pr dsense ', 'dsense', 'sense-body dsense_b']}):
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
        # Bilingual dictionaries: the translation of the definition (not of the examples)
        tag_body = html_meaning.find(attrs={'class': 'ddef_b'})
        translations = [self._prettify_string(tag.text) for tag in (tag_body or html_meaning).find_all(
            attrs={'class': 'dtrans'}) if not tag.find_parent(attrs={'class': 'dexamp'})]
        # (some pages print each translation twice)
        entry.word_translation = '; '.join(dict.fromkeys(t for t in translations if t))
        self.word_data.append(entry)

    def find_word_by_wl_entry(self, wl_entry):
        wd_entries = [wd for wd in self.word_data if wd.senseId == wl_entry.senseId]
        if len(wd_entries) == 1:
            return wd_entries[0]
        return None

    # ------------------------------------------------------------------
    # Media
    # ------------------------------------------------------------------

    def fetch_senses(self, word):
        """Definitions on the English page of word, with picture and audio addresses (see parse_senses).

        Returns (senses, exact): exact is False when the page came from
        Cambridge's search, i.e. it may be about a related word. Phrases like
        "walk on eggs/eggshells" or "pull (sb/sth) out" become an address
        without / and brackets; if that page doesn't exist or has no
        definitions, Cambridge's search is asked instead. Only reads pages;
        nothing else (audio, pictures) is downloaded. Raises CambridgeError if
        no page can be loaded.
        """
        slug = word_slug(word)
        if not slug:
            return [], True
        url = urljoin(BASE_URL, 'dictionary/{}/{}'.format(ENGLISH_PAGE, quote(slug.encode('utf-8'))))
        try:
            senses = parse_senses(self._open(url).read())
            if senses or slug == re.sub(r'\s+', '-', word.strip().lower()):
                return senses, True
        except CambridgeError:
            if re.fullmatch(r"[\w\s'-]+", word.strip()):
                raise  # a plain word: searching wouldn't find another page
        search = urljoin(BASE_URL, 'search/direct/?datasetsearch={}&q={}'.format(
            ENGLISH_PAGE, quote_plus(word.strip().encode('utf-8'))))
        return parse_senses(self._open(search).read()), False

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

    def ensure_session(self):
        """Make sure signed-in requests reach the server that holds the session.

        Cambridge sits behind several load-balanced servers; the session exists
        on one of them, and Cloudflare's __cflb cookie routes there. The saved
        sign-in may lack that cookie (or carry an expired one), so try until a
        request is answered as signed in and keep the __cflb that came with it.
        self.cookie is updated; callers may save it for next time.
        """
        if self._session_checked:
            return
        url = urljoin(BASE_URL, 'plus/myWordlists/getWordlists?page=0')
        for attempt in range(SESSION_TRIES):
            response = self._open(url, headers={'Accept': 'application/json'}, auth=True)
            if response.read().strip():
                balancer = _set_cookie_value(response, BALANCER_COOKIE)
                if balancer:
                    self.cookie = cookie_with(self.cookie, BALANCER_COOKIE, balancer)
                self._session_checked = True
                return
            # Wrong server (or really signed out): let Cloudflare pick again
            self.cookie = cookie_without(self.cookie, BALANCER_COOKIE)
        raise CambridgeError('Cambridge Dictionary says you are not signed in.')

    def fetch_wordlist_entries(self, wordlist_id):
        # https://dictionary.cambridge.org/plus/wordlist/21215803/entries/1/ (pages count from 1)
        self.ensure_session()
        seen = set()
        for page in range(1, 100):
            url = urljoin(BASE_URL, 'plus/wordlist/{}/entries/{}/'.format(wordlist_id, page))
            response = self._open(url, headers={'Accept': 'application/json'}, auth=True)
            word_list_json = json.loads(response.read())
            new_items = [item for item in word_list_json or [] if item.get('id') not in seen]
            if not new_items:
                break
            for item in new_items:
                seen.add(item.get('id'))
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
        self.ensure_session()
        wordlists, seen = [], set()
        # Pages count from 0 here (unlike wordlist entries, which count from 1)
        for page in range(0, 50):
            url = urljoin(BASE_URL, 'plus/myWordlists/getWordlists?page={}'.format(page))
            body = self._open(url, headers={'Accept': 'application/json'}, auth=True).read().strip()
            if not body:
                if page == 0:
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
        self.ensure_session()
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
