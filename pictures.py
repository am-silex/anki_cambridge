"""Picture links and audio helpers for downloading missing pictures and audio.

Find picture links in a note's Picture field and swap them for local media.

Old versions of the add-on stored a picture as a link to the image on the web.
Only the image's own address counts as such a link: addresses that merely
appear in an image's description (alt text) are left alone, and so are
pictures that are already local files. No Anki imports, so this can be tested
on its own.
"""

import html
import re

_IMG_TAG = re.compile(r'<img\b[^>]*>', re.IGNORECASE)
_SRC_ATTR = re.compile(r'''(\bsrc\s*=\s*)(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))''', re.IGNORECASE)
_WEB_ADDRESS = re.compile(r'^(?:https?:)?//\S+$', re.IGNORECASE)


def _src(match):
    return html.unescape(next(g for g in match.groups()[1:] if g is not None)).strip()


def _absolute(url):
    return 'https:' + url if url.startswith('//') else url


def picture_links(field):
    """Web addresses of the pictures in a Picture field, in order, without repeats.

    A field that is nothing but an address (the oldest format) counts as one picture.
    """
    links = []
    tags = _IMG_TAG.findall(field)
    if tags:
        for tag in tags:
            match = _SRC_ATTR.search(tag)
            if match and _WEB_ADDRESS.match(_src(match)):
                links.append(_absolute(_src(match)))
    else:
        text = html.unescape(re.sub(r'<[^>]*>', '', field)).strip()
        if _WEB_ADDRESS.match(text):
            links.append(_absolute(text))
    return list(dict.fromkeys(links))


def replace_links(field, media_names):
    """Point the pictures in field at local media; media_names maps web address -> file name.

    Addresses missing from media_names (downloads that failed) are kept as they are.
    """
    def local(name):
        return html.escape(name, quote=True)

    if not _IMG_TAG.search(field):
        links = picture_links(field)
        if links and links[0] in media_names:
            return '<img src="{}">'.format(local(media_names[links[0]]))
        return field

    def fix_tag(tag_match):
        tag = tag_match.group(0)
        src = _SRC_ATTR.search(tag)
        if not src or not _WEB_ADDRESS.match(_src(src)):
            return tag
        name = media_names.get(_absolute(_src(src)))
        if not name:
            return tag
        return tag[:src.start()] + src.group(1) + '"{}"'.format(local(name)) + tag[src.end():]

    return _IMG_TAG.sub(fix_tag, field)


def _plain_definition(text):
    """A definition as plain comparable text (without the translation line notes may carry)."""
    text = re.split(r'<br\s*/?>', text or '', maxsplit=1, flags=re.IGNORECASE)[0]
    text = html.unescape(re.sub(r'<[^>]*>', '', text))
    text = re.sub(r'\s+', ' ', text).strip()
    return re.sub(r'\s*:$', '', text).lower()


def match_sense(senses, definition, sense_id=''):
    """The sense (from parse_senses) a note was made from, or None.

    A note made with a Cambridge ID is matched by it; older notes by their
    definition text.
    """
    if sense_id:
        for sense in senses:
            if sense['sense_id'] == sense_id:
                return sense
    wanted = _plain_definition(definition)
    if not wanted:
        return None
    for sense in senses:
        if _plain_definition(sense['definition']) == wanted:
            return sense
    return None


def shared_audio(senses):
    """(uk, us) when every entry on the page sounds the same, else None.

    Lets a note whose definition changed on Cambridge still get its word's
    pronunciation; words like "record" (noun/verb) differ and get nothing.
    """
    pairs = {(sense['uk'], sense['us']) for sense in senses if sense['uk'] or sense['us']}
    return pairs.pop() if len(pairs) == 1 else None


def audio_extension(data):
    """File extension for audio bytes, or '' if data isn't a recording."""
    if not data:
        return ''
    if data.startswith(b'ID3') or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0):
        return '.mp3'
    if data.startswith(b'OggS'):
        return '.ogg'
    return ''


def image_extension(data):
    """File extension for image bytes, or '' if data isn't an image (e.g. an error page)."""
    if not data:
        return ''
    head = data[:16]
    if head.startswith(b'\xff\xd8\xff'):
        return '.jpg'
    if head.startswith(b'\x89PNG\r\n\x1a\n'):
        return '.png'
    if head.startswith((b'GIF87a', b'GIF89a')):
        return '.gif'
    if head.startswith(b'RIFF') and data[8:12] == b'WEBP':
        return '.webp'
    if head.startswith(b'BM'):
        return '.bmp'
    if data[4:12] in (b'ftypavif', b'ftypavis'):
        return '.avif'
    start = data[:1024].lstrip().lower()
    if start.startswith(b'<svg') or (start.startswith(b'<?xml') and b'<svg' in start):
        return '.svg'
    return ''
