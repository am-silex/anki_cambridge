import os
import re

from aqt import mw
from anki.utils import strip_html

from . import styles
from ._names import CAMBRIDGE_DECK, CAMBRIDGE_MODEL

fields = ['Word', 'Examples', 'Definition', 'Audio', 'Picture', 'Pronunciation', 'Grammar', 'Meaning',
          'SynonymAntonym']

DEFAULT_CONFIG = {'cookie': '', 'pronunciation_uk': True, 'pronunciation_us': True, 'wordlist_ids': []}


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
    return config


def update_config(config):
    mw.addonManager.writeConfig(get_module_name(), config)


# ----------------------------------------------------------------------
# Media
# ----------------------------------------------------------------------

def store_media(path, base_name):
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
        return mw.col.media.write_data(name + os.path.splitext(path)[1], data)
    except OSError:
        return ''


# ----------------------------------------------------------------------
# Notes
# ----------------------------------------------------------------------

def fill_note(word_entry, note):
    config = get_config()
    pronunciation_uk = config['pronunciation_uk']
    pronunciation_us = config['pronunciation_us']

    note['Word'] = word_entry.word_title
    note['Examples'] = "<br> ".join(word_entry.word_examples)
    note['Definition'] = word_entry.word_specific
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
            media_name = store_media(media, word_entry.word_title)
            if media_name:
                audio_field += '[sound:' + media_name + '] '
    note['Audio'] = audio_field

    picture_field = ''
    if word_entry.word_image:
        media_name = store_media(word_entry.word_image, word_entry.word_title)
        if media_name:
            picture_field = '<img src="' + media_name + '">'
    note['Picture'] = picture_field
    return note


def add_word(word_entry, model=None):
    """Create a note for word_entry in the Cambridge deck. Must run on the main thread."""
    collection = mw.col
    if model is None:
        model = prepare_model(collection)
    note = collection.new_note(model)
    fill_note(word_entry, note)
    collection.add_note(note, collection.decks.id(CAMBRIDGE_DECK))
    return note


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
    if model is None:
        return create_new_model(collection)
    existing = collection.models.field_names(model)
    missing = [f for f in fields if f not in existing]
    if missing:
        # Note type exists but is missing fields (e.g. user deleted one): add them back.
        for field in missing:
            collection.models.add_field(model, collection.models.new_field(field))
        collection.models.update_dict(model)
        model = collection.models.by_name(CAMBRIDGE_MODEL)
    return model


# ----------------------------------------------------------------------
# Maintenance
# ----------------------------------------------------------------------

def find_note_with_url_pictures(dialog, downloader):
    """Replace picture URLs stored in old notes with downloaded images."""
    note_ids = mw.col.find_notes('"Picture:*https*"')
    dialog.progress.setMaximum(len(note_ids))
    for n, note_id in enumerate(note_ids, start=1):
        note = mw.col.get_note(note_id)
        picture = downloader.get_tempfile_from_url(note['Picture'])
        media_name = store_media(picture, note['Word'])
        if media_name:
            note['Picture'] = '<img src="' + media_name + '">'
            mw.col.update_note(note)
        dialog.progress.setValue(n)
