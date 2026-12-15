"""Picture and audio helpers (pictures.py): finding web links, replacing them, sniffing file types."""
from cambridge_addon.pictures import audio_extension, image_extension, picture_links, replace_links

DOG = 'https://dictionary.cambridge.org/images/thumb/dog_noun_001_04800.jpg?version=6'


def test_address_only_in_alt_text_is_not_a_picture():
    field = '<img alt="Someone: &quot;things #hummocks https://t.co/fgCIg&quot;" src="paste-0cda.jpg">'
    assert picture_links(field) == []
    assert replace_links(field, {'https://t.co/fgCIg': 'x.jpg'}) == field


def test_link_in_src_is_replaced_and_other_attributes_kept():
    field = '<img alt="a dog" src="%s">' % DOG
    assert picture_links(field) == [DOG]
    assert replace_links(field, {DOG: 'dog.jpg'}) == '<img alt="a dog" src="dog.jpg">'
    assert replace_links(field, {}) == field  # failed download: unchanged


def test_field_that_is_only_an_address():
    assert picture_links(' https://x.org/a.png ') == ['https://x.org/a.png']
    assert replace_links('https://x.org/a.png', {'https://x.org/a.png': 'a.png'}) == '<img src="a.png">'


def test_mixed_local_and_remote_pictures():
    field = 'see <img src="local.png"> and <IMG SRC=\'//x.org/b.gif\' width=3>'
    assert picture_links(field) == ['https://x.org/b.gif']
    assert replace_links(field, {'https://x.org/b.gif': 'b.gif'}) == \
        'see <img src="local.png"> and <IMG SRC="b.gif" width=3>'


def test_text_mentioning_an_address_is_not_a_picture():
    assert picture_links('photo from https://x.org/a.png by me') == []


def test_html_escaped_ampersand_in_src():
    field = '<img src="https://x.org/a.jpg?x=1&amp;y=2">'
    assert picture_links(field) == ['https://x.org/a.jpg?x=1&y=2']
    assert replace_links(field, {'https://x.org/a.jpg?x=1&y=2': 'a.jpg'}) == '<img src="a.jpg">'


def test_image_types():
    assert image_extension(b'\xff\xd8\xff\xe0' + b'0' * 20) == '.jpg'
    assert image_extension(b'\x89PNG\r\n\x1a\n' + b'0' * 8) == '.png'
    assert image_extension(b'GIF89a....') == '.gif'
    assert image_extension(b'RIFF\x00\x00\x00\x00WEBPVP8 ') == '.webp'
    assert image_extension(b'<?xml version="1.0"?><svg xmlns=...') == '.svg'
    assert image_extension(b'<!DOCTYPE html><html>error</html>') == ''
    assert image_extension(None) == '' and image_extension(b'') == ''


def test_audio_types():
    assert audio_extension(b'ID3\x04' + b'0' * 10) == '.mp3'
    assert audio_extension(b'\xff\xfb\x90d') == '.mp3'
    assert audio_extension(b'OggS....') == '.ogg'
    assert audio_extension(b'<html>') == '' and audio_extension(None) == ''
