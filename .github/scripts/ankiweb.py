"""Upload a built add-on to AnkiWeb (used by the release workflow).

AnkiWeb has no official upload API. This does what its own upload page does
(ankiweb.net/shared/upload): sign in with /svc/account/login, read the add-on's
listing with /svc/shared/get-addon-info, and send the listing plus the file to
/svc/shared/upload-addon. Requests and answers are protobuf messages, encoded
here by hand (standard library only).

Usage:
  ANKIWEB_USERNAME=... ANKIWEB_PASSWORD=... python ankiweb.py FILE.ankiaddon
  python ankiweb.py FILE.ankiaddon --dry-run     # build the request, send nothing

Settings (add-on ID, title, tags, supported Anki versions) come from
.github/ankiweb.json; the description from .github/ankiweb-description.md.
Nothing secret is ever printed: not the password, not the session cookie.
"""

import argparse
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.request

BASE = 'https://ankiweb.net'
HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(HERE, '..', 'ankiweb.json')
DESCRIPTION = os.path.join(HERE, '..', 'ankiweb-description.md')
LOGIN_STATUS = {0: 'unknown answer', 1: 'signed in', 2: 'unknown user', 3: 'wrong password'}


class PublishError(Exception):
    pass


# ----------------------------------------------------------------------
# Protobuf, just enough for these messages
# ----------------------------------------------------------------------

def _varint(value):
    if value < 0:
        value += 1 << 64  # negative int32/int64: ten-byte two's complement
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _key(field, wire_type):
    return _varint(field << 3 | wire_type)


def _int(field, value):
    return _key(field, 0) + _varint(value)


def _bytes(field, value):
    if isinstance(value, str):
        value = value.encode('utf-8')
    return _key(field, 2) + _varint(len(value)) + value


def _read_varint(data, pos):
    result = shift = 0
    while True:
        if pos >= len(data):
            raise PublishError('Unexpected answer from AnkiWeb (truncated message).')
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        shift += 7
        if not byte & 0x80:
            return result, pos


def parse(data):
    """[(field, value)]; value is an int or bytes."""
    fields, pos = [], 0
    while pos < len(data):
        key, pos = _read_varint(data, pos)
        field, wire_type = key >> 3, key & 7
        if wire_type == 0:
            value, pos = _read_varint(data, pos)
        elif wire_type == 2:
            size, pos = _read_varint(data, pos)
            value, pos = data[pos:pos + size], pos + size
        elif wire_type == 1:
            value, pos = data[pos:pos + 8], pos + 8
        elif wire_type == 5:
            value, pos = data[pos:pos + 4], pos + 4
        else:
            raise PublishError('Unexpected answer from AnkiWeb (wire type {}).'.format(wire_type))
        fields.append((field, value))
    return fields


def _int32(value):
    value &= (1 << 64) - 1
    value = value - (1 << 64) if value >= 1 << 63 else value
    return value


# LoginRequest {1 username, 2 password}; LoginResponse {1 status, 2 token}
def encode_login(username, password):
    return _bytes(1, username) + _bytes(2, password)


def decode_login(data):
    status, token = 0, ''
    for field, value in parse(data):
        if field == 1:
            status = value
        elif field == 2:
            token = value.decode('utf-8')
    return status, token


# AddonInfo {1 addon_id, 2 title, 3 tags, 4 support_url, 5 description, 6 branches}
# Branch {1 min_version (uint32), 2 max_version (int32)}. As in Anki's manifest.json, a positive
# maximum is the newest version tested, and on the newest branch later versions get the file too
# (AnkiWeb shows "+"); a negative maximum is a hard limit: no Anki above it gets the file.
def decode_addon_info(data):
    info = {'addon_id': None, 'title': '', 'tags': '', 'support_url': '', 'description': '', 'branches': []}
    names = {2: 'title', 3: 'tags', 4: 'support_url', 5: 'description'}
    for field, value in parse(data):
        if field == 1:
            info['addon_id'] = value
        elif field in names:
            info[names[field]] = value.decode('utf-8')
        elif field == 6:
            branch = {'min_version': 0, 'max_version': 0}
            for sub, number in parse(value):
                if sub == 1:
                    branch['min_version'] = number
                elif sub == 2:
                    branch['max_version'] = _int32(number)
            info['branches'].append(branch)
    return info


def encode_addon_info(info):
    out = b''
    if info.get('addon_id') is not None:
        out += _int(1, info['addon_id'])
    out += _bytes(2, info['title']) + _bytes(3, info['tags']) + _bytes(4, info['support_url'])
    out += _bytes(5, info['description'])
    for branch in info['branches']:
        out += _bytes(6, _int(1, branch['min_version']) + _int(2, branch['max_version']))
    return out


# GetAddonInfoResponse {1 addon}; UploadAddonRequest {1 info, 2 file {1 zip_data, 2 branch_index}}
def decode_get_addon_info(data):
    for field, value in parse(data):
        if field == 1:
            return decode_addon_info(value)
    raise PublishError('AnkiWeb returned no listing for this add-on.')


def encode_upload(info, zip_data, branch_index):
    return _bytes(1, encode_addon_info(info)) + _bytes(2, _bytes(1, zip_data) + _int(2, branch_index))


def decode_upload(data):
    for field, value in parse(data):
        if field == 1:
            return value
    return None


# ----------------------------------------------------------------------
# Listing
# ----------------------------------------------------------------------

def place_branch(branches, min_version, max_version):
    """Return (branches, index) with a branch for [min_version, max_version].

    Like AnkiWeb's upload page: a branch starting at min_version is reused;
    otherwise earlier branches reaching min_version are closed just below it (so
    older Anki versions keep the file they have) and a new branch is added.
    """
    branches = [dict(b) for b in branches]
    for index, branch in enumerate(branches):
        if branch['min_version'] == min_version:
            branch['max_version'] = max_version
            return branches, index
    kept = []
    for branch in branches:
        if branch['min_version'] >= min_version:
            continue  # would overlap the new branch; its Anki versions get the new file
        if abs(branch['max_version']) >= min_version:
            branch['max_version'] = min_version - 1
        kept.append(branch)
    kept.append({'min_version': min_version, 'max_version': max_version})
    return kept, len(kept) - 1


def build_listing(current, settings, description):
    info = dict(current)
    info['addon_id'] = settings['addon_id']
    for key in ('title', 'tags', 'support_url'):
        if settings.get(key):
            info[key] = settings[key]
    if description:
        info['description'] = description
    info['branches'], index = place_branch(current.get('branches', []), settings['min_version'],
                                           settings['max_version'])
    return info, index


def describe_branch(branch, newest=False):
    def point(version):
        version = abs(version)
        if version < 1000:
            return '2.1.{}'.format(version)
        text = '{}.{:02d}'.format(version // 10000, version // 100 % 100)
        return text + ('.{}'.format(version % 100) if version % 100 else '')
    if branch['max_version'] < 0:
        later = ' only'
    else:
        later = ' and later' if newest else ''
    return 'Anki {} to {}{}'.format(point(branch['min_version']), point(branch['max_version']), later)


# ----------------------------------------------------------------------
# AnkiWeb
# ----------------------------------------------------------------------

class AnkiWeb:
    def __init__(self):
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookies))

    def call(self, path, body):
        request = urllib.request.Request(BASE + path, data=body, method='POST', headers={
            'Content-Type': 'application/octet-stream', 'User-Agent': 'anki_cambridge release workflow'})
        try:
            with self.opener.open(request, timeout=120) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code == 403:
                raise PublishError('AnkiWeb refused {} (403): not signed in, or not allowed.'.format(path))
            text = error.read()[:300].decode('utf-8', 'replace').strip()
            raise PublishError('AnkiWeb answered {} for {}: {}'.format(error.code, path, text))
        except urllib.error.URLError as error:
            raise PublishError('Could not reach AnkiWeb: {}'.format(error.reason))

    def login(self, username, password):
        status, _token = decode_login(self.call('/svc/account/login', encode_login(username, password)))
        if status != 1:
            raise PublishError('AnkiWeb sign-in failed: {}.'.format(LOGIN_STATUS.get(status, status)))
        if not any(cookie.name == 'ankiweb' for cookie in self.cookies):
            raise PublishError('AnkiWeb accepted the sign-in but set no session cookie; its sign-in may have '
                               'changed.')

    def addon_info(self, addon_id):
        return decode_get_addon_info(self.call('/svc/shared/get-addon-info', _int(1, addon_id)))

    def upload(self, info, zip_data, branch_index):
        return decode_upload(self.call('/svc/shared/upload-addon', encode_upload(info, zip_data, branch_index)))


def describe_branches(branches):
    return '; '.join(describe_branch(b, i == len(branches) - 1) for i, b in enumerate(branches))


def load_settings():
    with open(SETTINGS, encoding='utf-8') as f:
        settings = json.load(f)
    for key in ('addon_id', 'min_version', 'max_version'):
        if not isinstance(settings.get(key), int):
            raise PublishError('{} needs a whole number for "{}".'.format(SETTINGS, key))
    description = ''
    if os.path.exists(DESCRIPTION):
        with open(DESCRIPTION, encoding='utf-8') as f:
            description = f.read().strip()
    return settings, description


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('file', help='the .ankiaddon to upload')
    parser.add_argument('--dry-run', action='store_true', help="don't contact AnkiWeb")
    args = parser.parse_args(argv)

    with open(args.file, 'rb') as f:
        zip_data = f.read()
    if not zip_data.startswith(b'PK\x03\x04'):
        raise PublishError('{} is not a zip file.'.format(args.file))
    settings, description = load_settings()

    if args.dry_run:
        current = {'title': '', 'tags': '', 'support_url': '', 'description': '',
                   'branches': [{'min_version': 0, 'max_version': 0}]}
    else:
        username = os.environ.get('ANKIWEB_USERNAME', '').strip()
        password = os.environ.get('ANKIWEB_PASSWORD', '')
        if not username or not password:
            raise PublishError('ANKIWEB_USERNAME and ANKIWEB_PASSWORD must be set.')
        web = AnkiWeb()
        web.login(username, password)
        print('Signed in to AnkiWeb.')
        current = web.addon_info(settings['addon_id'])
        print('Current listing: "{}", {}.'.format(
            current['title'], describe_branches(current['branches']) or 'no versions'))

    info, index = build_listing(current, settings, description)
    print('Uploading {} ({} KB) for {}.'.format(os.path.basename(args.file), len(zip_data) // 1024,
                                               describe_branch(info['branches'][index], index == len(info['branches']) - 1)))
    print('Versions after upload: {}.'.format(describe_branches(info['branches'])))
    if args.dry_run:
        request = encode_upload(info, zip_data, index)
        print('Dry run: request of {} bytes built; nothing sent.'.format(len(request)))
        return 0
    addon_id = web.upload(info, zip_data, index)
    print('Uploaded: {}/shared/info/{}'.format(BASE, addon_id or settings['addon_id']))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except PublishError as error:
        print('::error::{}'.format(error))
        sys.exit(1)
