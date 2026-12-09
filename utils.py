from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import re
import threading

from anki.collection import AddNoteRequest
from anki.errors import AbortSchemaModification, NotFoundError
from anki.utils import strip_html
from aqt import mw
from aqt.operations import CollectionOp, QueryOp
from aqt.utils import showInfo, tooltip

from . import styles
from .Cambridge import DEFAULT_DICTIONARIES, CambridgeError, CDDownloader
from .pictures import (audio_extension, image_extension, match_sense, picture_links, replace_links,
                       shared_audio)
from ._names import CAMBRIDGE_DECK, CAMBRIDGE_MODEL
from .wordlist_plan import ImportedIndex

# Cambridge sense ID (e.g. ID_00035581_01): tracks which definitions were imported
ID_FIELD = 'CambridgeID'

# Cambridge pages looked up at the same time by Download missing pictures and audio
PICTURE_WORKERS = 4

fields = ['Word', 'Examples', 'Definition', 'Audio', 'Picture', 'Pronunciation', 'Grammar', 'Meaning',
          'SynonymAntonym', ID_FIELD]

DEFAULT_CONFIG = {'cookie': '', 'deck': CAMBRIDGE_DECK, 'pronunciation_uk': True, 'pronunciation_us': True,
                  'choose_dictionaries': False, 'dictionaries': list(DEFAULT_DICTIONARIES), 'dictionary_list': [],
                  'wordlists': []}


# ----------------------------------------------------------------------
# Config (stored by Anki in meta.json, so it survives add-on updates)
# ----------------------------------------------------------------------

def get_module_name():
    return __name__.split(".")[0]


def get_addon_dir():
    return os.path.dirname(os.path.abspath(__file__))


def get_config():
    config = dict(DEFAULT_CONFIG)
    config.update(mw.addonManager.getConfig(get_module_name()) or {})
    config['deck'] = (config.get('deck') or '').strip() or CAMBRIDGE_DECK
    # Up to 0.2.0 only the IDs of the lists to import were stored
    legacy_ids = config.pop('wordlist_ids', None) or []
    if not config.get('wordlists') and legacy_ids:
        config['wordlists'] = [{'id': str(i), 'name': str(i), 'count': None, 'mine': False, 'selected': True}
                               for i in legacy_ids]
    config['wordlists'] = list(config.get('wordlists') or [])
    config['choose_dictionaries'] = bool(config.get('choose_dictionaries'))
    chosen = []
    for dictionary in config.get('dictionaries') or []:
        if not isinstance(dictionary, str) or not dictionary.strip():
            continue
        dictionary = dictionary.strip()
        if '/' not in dictionary and 'english/' + dictionary in DEFAULT_DICTIONARIES:
            dictionary = 'english/' + dictionary  # 'cald4' -> 'english/cald4'
        if dictionary not in chosen:
            chosen.append(dictionary)
    # An empty choice would find nothing, so it means the default
    config['dictionaries'] = chosen or list(DEFAULT_DICTIONARIES)
    config['dictionary_list'] = [d for d in config.get('dictionary_list') or []
                                 if isinstance(d, dict) and d.get('id') and d.get('name')]
    return config


def lookup_dictionaries(config):
    """(dictionaries, names) to pass to CDDownloader.get_word_defs for a lookup."""
    if not config['choose_dictionaries']:
        return None, {}
    return config['dictionaries'], {d['id']: d['name'] for d in config['dictionary_list']}


def selected_wordlist_ids(config):
    return [w['id'] for w in config['wordlists'] if w.get('selected')]


def update_config(config):
    mw.addonManager.writeConfig(get_module_name(), config)


# ----------------------------------------------------------------------
# Media
# ----------------------------------------------------------------------

def media_base_name(text):
    """A file name (without extension) made from a note's word."""
    return re.sub(r'[\\/:*?\'"<>|]', '', strip_html(text or '')).strip() or 'cambridge'


def store_media(col, path, base_name):
    """Copy a downloaded temp file into the collection's media folder.

    Returns the media file name ('' on failure). Anki picks a unique name if
    a different file with the same name already exists.
    """
    if not path:
        return ''
    try:
        with open(path, 'rb') as f:
            data = f.read()
        return col.media.write_data(media_base_name(base_name) + os.path.splitext(path)[1], data)
    except OSError:
        return ''


# ----------------------------------------------------------------------
# Notes
# ----------------------------------------------------------------------

def fill_note(col, word_entry, note, config):
    pronunciation_uk = config['pronunciation_uk']
    pronunciation_us = config['pronunciation_us']

    note['Word'] = word_entry.word_title
    note['Examples'] = "<br> ".join(word_entry.word_examples)
    note['Definition'] = word_entry.word_specific
    if getattr(word_entry, 'word_translation', ''):
        note['Definition'] += '<br><i>{}</i>'.format(word_entry.word_translation)
    pronunciation = []
    if pronunciation_uk and word_entry.word_pro_uk:
        pronunciation.append(word_entry.word_pro_uk)
    if pronunciation_us and word_entry.word_pro_us:
        pronunciation.append(word_entry.word_pro_us)
    note['Pronunciation'] = ' '.join(pronunciation)
    note['Grammar'] = word_entry.word_part_of_speech
    note['Meaning'] = word_entry.word_general

    audio_field = ''
    for wanted, media in ((pronunciation_uk, word_entry.word_uk_media),
                          (pronunciation_us, word_entry.word_us_media)):
        if wanted and media:
            media_name = store_media(col, media, word_entry.word_title)
            if media_name:
                audio_field += '[sound:' + media_name + '] '
    note['Audio'] = audio_field

    picture_field = ''
    if word_entry.word_image:
        media_name = store_media(col, word_entry.word_image, word_entry.word_title)
        if media_name:
            picture_field = '<img src="' + media_name + '">'
    note['Picture'] = picture_field
    if ID_FIELD in note:
        note[ID_FIELD] = word_entry.senseId or ''
    return note


def add_notes(parent, word_entries, on_done=None):
    """Add one note per word entry in the background (undoable as one step).

    on_done(count, deck_name) is called on the main thread afterwards.
    """
    word_entries = list(word_entries)
    if not word_entries:
        return
    config = get_config()
    ensure_note_type()

    def op(col):
        model = prepare_model(col)
        deck_id = col.decks.id(config['deck'])
        requests = [AddNoteRequest(fill_note(col, entry, col.new_note(model), config), deck_id)
                    for entry in word_entries]
        return col.add_notes(requests)

    def success(_changes):
        if on_done:
            on_done(len(word_entries), config['deck'])
        else:
            tooltip('Added {} to “{}”'.format(plural(len(word_entries), 'note'), config['deck']), parent=mw)

    CollectionOp(parent, op).success(success).run_in_background()


def imported_index(col):
    """Which Cambridge definitions are already in the collection (see ImportedIndex)."""
    model = col.models.by_name(CAMBRIDGE_MODEL)
    if model is None:
        return ImportedIndex()
    names = col.models.field_names(model)
    if 'Word' not in names or 'Definition' not in names:
        return ImportedIndex()
    word_idx, def_idx = names.index('Word'), names.index('Definition')
    id_idx = names.index(ID_FIELD) if ID_FIELD in names else None
    sense_ids, pairs = set(), set()
    for flds in col.db.list('select flds from notes where mid = ?', model['id']):
        values = flds.split('\x1f')
        if id_idx is not None and id_idx < len(values) and values[id_idx].strip():
            sense_ids.add(values[id_idx].strip())
        if len(values) > max(word_idx, def_idx):
            pairs.add((strip_html(values[word_idx]).strip(), strip_html(values[def_idx]).strip()))
    return ImportedIndex(sense_ids, pairs)


def plural(count, word):
    return '{} {}{}'.format(count, word, '' if count == 1 else 's')


# ----------------------------------------------------------------------
# Note type
# ----------------------------------------------------------------------

def create_new_model(collection):
    models = collection.models
    model = models.new(CAMBRIDGE_MODEL)
    model['css'] = styles.model_css
    for field in fields:
        models.add_field(model, models.new_field(field))
    for name, qfmt, afmt in (('Recognition', styles.std_word, styles.std_word_def_sound),
                             ('Recall', styles.std_def, styles.std_def_word_sound),
                             ('Sound', styles.std_sound, styles.std_sound_word_def)):
        template = models.new_template(name)
        template['qfmt'] = qfmt
        template['afmt'] = afmt
        models.add_template(model, template)
    models.add(model)
    return models.by_name(CAMBRIDGE_MODEL)


def prepare_model(collection):
    """Return the Cambridge note type, creating it if it doesn't exist yet."""
    model = collection.models.by_name(CAMBRIDGE_MODEL)
    return model if model is not None else create_new_model(collection)


def ensure_note_type():
    """Make sure the Cambridge note type exists and has all fields. Main thread only.

    Adding a field to an existing note type needs a one-time full sync, so Anki
    asks first; if the user declines, notes are added without the new fields.
    """
    col = mw.col
    model = col.models.by_name(CAMBRIDGE_MODEL)
    if model is None:
        create_new_model(col)
        return
    missing = [f for f in fields if f not in col.models.field_names(model)]
    if not missing:
        return
    try:
        col.mod_schema(check=True)
    except AbortSchemaModification:
        return
    for field in missing:
        col.models.add_field(model, col.models.new_field(field))
    col.models.update_dict(model)


# ----------------------------------------------------------------------
# Maintenance
# ----------------------------------------------------------------------

def _checked_words_path():
    # user_files is kept by Anki when the add-on is updated
    return os.path.join(get_addon_dir(), 'user_files', 'media_checked.json')


def checked_media_words():
    """Words Cambridge was already checked for by Download missing pictures and audio."""
    try:
        with open(_checked_words_path(), encoding='utf-8') as f:
            words = json.load(f).get('words', [])
        return {w for w in words if isinstance(w, str)}
    except (OSError, ValueError, AttributeError):
        return set()


def save_checked_media_words(words):
    path = _checked_words_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({'words': sorted(words)}, f, ensure_ascii=False, indent=0)
    except OSError:
        pass  # only costs a slower next run


def download_missing_media(parent, recheck=False, on_done=None):
    """Download missing pictures and audio for Cambridge notes (background, undoable).

    - Notes with an empty Picture or Audio field: their word is looked up once
      on Cambridge. A note gets the picture of its own definition, if it has
      one, and the UK/US recordings ticked in Settings of its own entry (or the
      word's, when all its entries sound the same).
    - Notes from old versions of the add-on whose picture is a web link: the
      picture is downloaded and stored in Anki. Local pictures, and addresses
      that only appear in an image's description, are left alone.

    Everything is downloaded first without changing anything; the notes are
    then updated in one step that Edit > Undo can take back. Esc stops the
    downloads and keeps what was found so far. A download is kept only if it
    really is a picture or a recording.

    Words whose Cambridge page was read are remembered and skipped next time,
    unless recheck is set. on_done() runs after the summary.
    """
    title = 'Download missing pictures and audio'
    stop = threading.Event()
    note_type = '"note:{}"'.format(CAMBRIDGE_MODEL)
    config = get_config()
    regions = [r for r in ('uk', 'us') if config['pronunciation_' + r]]

    def progress(done, total):
        def update():
            if mw.progress.want_cancel():
                stop.set()
            label = ('Stopping…' if stop.is_set() else
                     'Checking Cambridge for pictures and audio: {} of {}\n'
                     '(press Esc to stop and keep what was found)'.format(done, total))
            mw.progress.update(label=label, value=done, max=total)
        mw.taskman.run_on_main(update)

    def media(downloader, url, kind):
        """(bytes, extension) of the picture or recording at url, or None."""
        data = downloader.get_data_from_url(url)
        extension = image_extension(data) if kind == 'picture' else audio_extension(data)
        return (data, extension) if extension else None

    def gather(col):
        linked = {}   # note id -> word, for notes whose picture is a web link
        for note_id in col.find_notes('{} "Picture:*//*"'.format(note_type)):
            note = col.get_note(note_id)
            if picture_links(note['Picture']):
                linked[note_id] = note['Word']
        links = list(dict.fromkeys(url for note_id in linked
                                   for url in picture_links(col.get_note(note_id)['Picture'])))
        by_word = {}  # word -> [note]
        query = '{} (Picture: OR Audio:)'.format(note_type) if regions else '{} Picture:'.format(note_type)
        for note_id in col.find_notes(query):
            note = col.get_note(note_id)
            word = strip_html(note['Word']).strip()
            if word:
                by_word.setdefault(word, []).append({
                    'id': note_id, 'definition': note['Definition'],
                    'sense_id': note[ID_FIELD] if ID_FIELD in note else '',
                    'picture': not note['Picture'].strip(), 'audio': bool(regions) and not note['Audio'].strip()})
        checked = checked_media_words()
        remembered = 0
        if not recheck:
            remembered = sum(1 for word in by_word if word.lower() in checked)
            by_word = {word: notes for word, notes in by_word.items() if word.lower() not in checked}

        found = {'linked': linked, 'links': {}, 'pictures': {}, 'audio': {}, 'words': len(by_word),
                 'failed_words': [], 'unchecked_words': 0, 'remembered': remembered,
                 'no_picture': 0, 'broken_picture': 0, 'no_audio': 0, 'broken_audio': 0}
        total = len(links) + len(by_word)

        def fetch_link(url):
            return 'link', url, media(CDDownloader(), url, 'picture')

        def fetch_word(word):
            if stop.is_set():
                return 'skipped', word, None
            downloader = CDDownloader()
            try:
                senses, exact = downloader.fetch_senses(word)
            except CambridgeError:
                return 'failed', word, None
            # A page found by Cambridge's search may be another word's: only exact matches count there
            shared = shared_audio(senses) if exact else None
            cache = {}

            def get(url, kind):
                if url not in cache:
                    cache[url] = media(downloader, url, kind)
                return cache[url]

            records = []
            for note in by_word[word]:
                sense = match_sense(senses, note['definition'], note['sense_id'])
                record = {'id': note['id'], 'picture': '', 'audio': ''}
                if note['picture']:
                    url = sense['picture'] if sense else ''
                    image = get(url, 'picture') if url else None
                    record['picture'] = image if image else ('broken' if url else 'none')
                if note['audio']:
                    pair = (sense['uk'], sense['us']) if sense and (sense['uk'] or sense['us']) else shared
                    urls = [u for u in (dict(zip(('uk', 'us'), pair)).get(r) for r in regions) if u] if pair else []
                    sounds = [s for s in (get(u, 'audio') for u in urls) if s]
                    record['audio'] = sounds if sounds else ('broken' if urls else 'none')
                records.append(record)
            return 'word', word, records

        done = 0
        progress(done, total)
        with ThreadPoolExecutor(max_workers=PICTURE_WORKERS) as pool:
            jobs = [pool.submit(fetch_link, url) for url in links]
            jobs += [pool.submit(fetch_word, word) for word in by_word]
            for job in as_completed(jobs):
                kind, key, value = job.result()
                if kind == 'link':
                    found['links'][key] = value
                elif kind == 'failed':
                    found['failed_words'].append(key)
                elif kind == 'skipped':
                    found['unchecked_words'] += 1
                else:
                    checked.add(key.lower())
                    for record in value:
                        for field, key_ in (('picture', 'pictures'), ('audio', 'audio')):
                            outcome = record[field]
                            if outcome in ('none', 'broken'):
                                found['{}_{}'.format('no' if outcome == 'none' else 'broken', field)] += 1
                            elif outcome:
                                found[key_][record['id']] = outcome
                done += 1
                progress(done, total)
        save_checked_media_words(checked)
        return found

    def save(found):
        result = {'linked': 0, 'link_failed': [], 'pictures': 0, 'audio': 0}

        def op(col):
            undo = col.add_custom_undo_entry(title)
            changed = {}

            def note_of(note_id):
                if note_id not in changed:
                    try:
                        return col.get_note(note_id)
                    except NotFoundError:  # deleted while downloading
                        return None
                return changed[note_id]

            for note_id, word in found['linked'].items():
                note = note_of(note_id)
                if note is None:
                    continue
                names = {}
                failed = False
                for url in picture_links(note['Picture']):
                    image = found['links'].get(url)
                    if image is None:
                        failed = True
                        continue
                    names[url] = col.media.write_data(media_base_name(word) + image[1], image[0])
                new_field = replace_links(note['Picture'], names)
                if new_field != note['Picture']:
                    note['Picture'] = new_field
                    changed[note_id] = note
                    result['linked'] += 1
                if failed:
                    result['link_failed'].append(strip_html(word or '').strip() or str(note_id))
            for note_id, image in found['pictures'].items():
                note = note_of(note_id)
                if note is None or note['Picture'].strip():  # got a picture meanwhile
                    continue
                name = col.media.write_data(media_base_name(note['Word']) + image[1], image[0])
                note['Picture'] = '<img src="{}">'.format(name)
                changed[note_id] = note
                result['pictures'] += 1
            for note_id, sounds in found['audio'].items():
                note = note_of(note_id)
                if note is None or note['Audio'].strip():
                    continue
                note['Audio'] = ''.join('[sound:{}] '.format(
                    col.media.write_data(media_base_name(note['Word']) + extension, data))
                    for data, extension in sounds)
                changed[note_id] = note
                result['audio'] += 1
            if changed:
                col.update_notes(list(changed.values()))
            return col.merge_undo_entries(undo)

        if not found['linked'] and not found['pictures'] and not found['audio']:
            report(found, result)
            return
        CollectionOp(parent, op).success(lambda _changes: report(found, result)).run_in_background()

    def names(words):
        return ', '.join(words[:10]) + (', …' if len(words) > 10 else '')

    def report(found, result):
        lines = ['Added pictures to {} and audio to {}.'.format(plural(result['pictures'], 'note'),
                                                               plural(result['audio'], 'note'))]
        if found['words']:
            checked = found['words'] - found['unchecked_words'] - len(found['failed_words'])
            lines.append('Checked {} of {} on Cambridge.'.format(checked, plural(found['words'], 'word')))
        if found['remembered']:
            lines.append('Skipped {} already checked before (tick "Check words again" to include them).'.format(
                plural(found['remembered'], 'word')))
        if found['no_picture'] or found['no_audio']:
            lines.append('Cambridge has nothing for their meaning: no picture for {}, no audio for {}.'.format(
                plural(found['no_picture'], 'note'), plural(found['no_audio'], 'note')))
        if found['broken_picture'] or found['broken_audio']:
            lines.append("Found on Cambridge but couldn't be downloaded (run it again later): pictures for {}, "
                         'audio for {}.'.format(plural(found['broken_picture'], 'note'),
                                                plural(found['broken_audio'], 'note')))
        if found['failed_words']:
            lines.append("Couldn't load Cambridge's page for {}: {}".format(
                plural(len(found['failed_words']), 'word'), names(found['failed_words'])))
        if found['unchecked_words']:
            lines.append('Stopped early: {} not checked. Run it again to check them.'.format(
                plural(found['unchecked_words'], 'word')))
        if not regions:
            lines.append('Audio was skipped: neither UK nor US pronunciation is ticked in Settings.')
        if result['linked']:
            lines.append('Stored pictures that were web links: {}.'.format(plural(result['linked'], 'note')))
        if result['link_failed']:
            lines.append("Some picture links couldn't be downloaded or weren't pictures, so they were kept "
                         '({}): {}'.format(plural(len(result['link_failed']), 'note'), names(result['link_failed'])))
        if result['pictures'] or result['audio'] or result['linked']:
            lines.append('Edit > Undo takes this back.')
        showInfo('\n\n'.join(lines), parent=parent, title=title)
        if on_done:
            on_done()

    QueryOp(parent=parent, op=gather, success=save) \
        .with_progress('Looking for notes without pictures or audio…').run_in_background()
