import os
import re

from anki.collection import AddNoteRequest
from anki.errors import AbortSchemaModification
from anki.utils import strip_html
from aqt import mw
from aqt.operations import CollectionOp, QueryOp
from aqt.utils import tooltip

from . import styles
from .Cambridge import DEFAULT_DICTIONARIES
from ._names import CAMBRIDGE_DECK, CAMBRIDGE_MODEL
from .wordlist_plan import ImportedIndex

# Cambridge sense ID (e.g. ID_00035581_01): tracks which definitions were imported
ID_FIELD = 'CambridgeID'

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

def store_media(col, path, base_name):
    """Copy a downloaded temp file into the collection's media folder.

    Returns the media file name ('' on failure). Anki picks a unique name if
    a different file with the same name already exists.
    """
    if not path:
        return ''
    name = re.sub(r'[\\/:*?\'"<>|]', '', strip_html(base_name or '')).strip() or 'cambridge'
    try:
        with open(path, 'rb') as f:
            data = f.read()
        return col.media.write_data(name + os.path.splitext(path)[1], data)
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

def download_url_pictures(parent, downloader):
    """Replace picture URLs stored in old notes with downloaded images (background)."""

    def op(col):
        updated = 0
        for note_id in col.find_notes('"Picture:*http*"'):
            note = col.get_note(note_id)
            url = strip_html(note['Picture']).strip()
            match = re.search(r'https?://[^\s"\'<>]+', note['Picture'])
            if match:
                url = match.group(0)
            media_name = store_media(col, downloader.get_tempfile_from_url(url), note['Word'])
            if media_name:
                note['Picture'] = '<img src="' + media_name + '">'
                col.update_note(note)
                updated += 1
        return updated

    QueryOp(parent=parent, op=op,
            success=lambda n: tooltip('Downloaded pictures for {}'.format(plural(n, 'note')), parent=parent)) \
        .with_progress('Downloading pictures for older notes…').run_in_background()
