"""Build the .ankiaddon file from the files tracked by git (used by the release workflow).

Usage: python build_addon.py [--tag v0.2.0] [--out dist]

The tag, if given, must match __version__ in __init__.py. Repository-only
files (.github, tests, .gitignore, README.md, ...) are left out; manifest.json gets
the version so Anki shows it in the add-on list. Prints the file's path.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
LEAVE_OUT = re.compile(r'^(\.github/|\.git|README\.md$|meta\.json$|user_files/|tests/)')


def addon_version():
    with open(os.path.join(ROOT, '__init__.py'), encoding='utf-8') as f:
        match = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', f.read(), re.MULTILINE)
    if not match:
        sys.exit('__version__ not found in __init__.py')
    return match.group(1)


def tracked_files():
    output = subprocess.run(['git', 'ls-files', '-z'], cwd=ROOT, check=True, capture_output=True).stdout
    return sorted(p for p in output.decode('utf-8').split('\0') if p and not LEAVE_OUT.match(p))


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--tag', default='')
    parser.add_argument('--out', default=os.path.join(ROOT, 'dist'))
    args = parser.parse_args(argv)

    version = addon_version()
    if args.tag and args.tag.lstrip('v') != version:
        sys.exit('Tag {} does not match __version__ = "{}" in __init__.py'.format(args.tag, version))

    files = tracked_files()
    for path in files:  # stop on a syntax error before anything is built
        if path.endswith('.py'):
            with open(os.path.join(ROOT, path), encoding='utf-8') as f:
                compile(f.read(), path, 'exec')

    os.makedirs(args.out, exist_ok=True)
    target = os.path.join(args.out, 'cambridge-dictionary-{}.ankiaddon'.format(version))
    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as addon:
        for path in files:
            if path == 'manifest.json':
                with open(os.path.join(ROOT, path), encoding='utf-8') as f:
                    manifest = json.load(f)
                manifest['human_version'] = version
                addon.writestr(path, json.dumps(manifest, indent=2) + '\n')
            else:
                addon.write(os.path.join(ROOT, path), path)
    print(target)
    return 0


if __name__ == '__main__':
    sys.exit(main())
