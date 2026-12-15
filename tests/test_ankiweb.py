"""The AnkiWeb upload script (.github/scripts/ankiweb.py): messages, version ranges, errors.

Nothing is sent: the network call is replaced where a test needs an answer.
"""
import json
import os

import pytest

import ankiweb as A

INFO = {'addon_id': 1875288089, 'title': 'Cambridge Dictionary', 'tags': 't', 'support_url': 'u',
        'description': 'Ünïcode <b>desc</b>',
        'branches': [{'min_version': 0, 'max_version': 49}, {'min_version': 50, 'max_version': 250200}]}


def test_login_messages():
    assert A.encode_login('a' * 16, 'pw') == b'\n\x10' + b'a' * 16 + b'\x12\x02pw'
    assert A.decode_login(b'\x08\x01\x12\x03tok') == (1, 'tok')
    assert A.decode_login(b'\x08\x03') == (3, '')


def test_addon_info_round_trip():
    data = A.encode_addon_info(INFO)
    assert A.decode_addon_info(data) == INFO
    assert A.decode_get_addon_info(A._bytes(1, data)) == INFO
    negative = dict(INFO, branches=[{'min_version': 50, 'max_version': -250200}])
    assert A.decode_addon_info(A.encode_addon_info(negative)) == negative  # int32: ten-byte varint
    assert A._varint(-1) == b'\xff' * 9 + b'\x01'


def test_upload_message():
    request = A.parse(A.encode_upload(INFO, b'PK\x03\x04zip', 1))
    assert request[0] == (1, A.encode_addon_info(INFO))
    assert A.parse(request[1][1]) == [(1, b'PK\x03\x04zip'), (2, 1)]
    assert A.decode_upload(A._int(1, 1875288089)) == 1875288089
    assert A._read_varint(A._varint(1875288089), 0) == (1875288089, 5)


def branch(low, high):
    return {'min_version': low, 'max_version': high}


@pytest.mark.parametrize('current, expected, index', [
    ([branch(0, 0)], [branch(0, 0), branch(50, 250200)], 1),
    ([branch(0, -45)], [branch(0, -45), branch(50, 250200)], 1),     # a hard limit below the new range stays
    ([branch(0, 99)], [branch(0, 49), branch(50, 250200)], 1),       # overlapping range closed below the new one
    ([branch(0, -99)], [branch(0, 49), branch(50, 250200)], 1),
    ([branch(0, 49), branch(50, -231000)], [branch(0, 49), branch(50, 250200)], 1),  # same start: reused
    ([branch(0, 49), branch(60, -99)], [branch(0, 49), branch(50, 250200)], 1),     # newer range replaced
    ([], [branch(50, 250200)], 0),
])
def test_place_branch(current, expected, index):
    assert A.place_branch(current, 50, 250200) == (expected, index)


def test_describe_branches():
    # As in Anki's manifest: negative maximum = hard limit; positive on the newest range = and later
    assert A.describe_branch(branch(50, -250200)) == 'Anki 2.1.50 to 25.02 only'
    assert A.describe_branch(branch(50, 260905), True) == 'Anki 2.1.50 to 26.09.5 and later'
    assert A.describe_branch(branch(0, 0)) == 'Anki 2.1.0 to 2.1.0'
    assert A.describe_branches([branch(0, 0), branch(50, 260905)]) == \
        'Anki 2.1.0 to 2.1.0; Anki 2.1.50 to 26.09.5 and later'


def test_listing_keeps_ankiweb_values_where_settings_say_nothing():
    current = dict(INFO, title='Old', description='old desc', branches=[branch(0, 0)])
    listing, index = A.build_listing(current, {'addon_id': 1875288089, 'title': '', 'min_version': 50,
                                               'max_version': 1}, '')
    assert listing['title'] == 'Old' and listing['description'] == 'old desc' and index == 1
    listing, _ = A.build_listing(current, {'addon_id': 1875288089, 'title': 'New', 'min_version': 50,
                                           'max_version': 1}, 'D')
    assert listing['title'] == 'New' and listing['description'] == 'D'


def test_repository_settings_allow_newer_anki():
    """The listing in .github/ankiweb.json must not cap Anki versions (a negative maximum would)."""
    settings, _ = A.load_settings()
    assert settings['max_version'] > 0
    assert settings['min_version'] <= settings['max_version']


def test_not_a_zip(tmp_path):
    path = tmp_path / 'x.ankiaddon'
    path.write_bytes(b'not a zip')
    with pytest.raises(A.PublishError, match='not a zip'):
        A.main([str(path), '--dry-run'])


def test_missing_credentials(tmp_path, monkeypatch):
    monkeypatch.delenv('ANKIWEB_USERNAME', raising=False)
    monkeypatch.delenv('ANKIWEB_PASSWORD', raising=False)
    path = tmp_path / 'x.ankiaddon'
    path.write_bytes(b'PK\x03\x04x')
    with pytest.raises(A.PublishError, match='must be set'):
        A.main([str(path)])


class FakeAnkiWeb(A.AnkiWeb):
    def __init__(self, answer):
        super().__init__()
        self.answer = answer

    def call(self, path, body):
        return self.answer


def test_wrong_password():
    with pytest.raises(A.PublishError, match='wrong password'):
        FakeAnkiWeb(b'\x08\x03').login('u', 'p')


def test_signed_in_without_session_cookie():
    with pytest.raises(A.PublishError, match='no session cookie'):
        FakeAnkiWeb(b'\x08\x01\x12\x01t').login('u', 'p')


def test_settings_file_is_valid_json():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, '.github', 'ankiweb.json'), encoding='utf-8') as f:
        assert json.load(f)['addon_id'] == 1875288089
