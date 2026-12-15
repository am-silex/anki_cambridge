"""Shared setup for the offline tests.

No Anki, Qt or network is needed: tests/stubs holds tiny fake versions of the
anki and aqt pieces the add-on uses, and every Cambridge or AnkiWeb answer is
faked in the test itself. The add-on's own files are loaded as the package
``cambridge_addon`` without running its __init__.py (which builds menus).
"""
import os
import sys
import types

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

sys.path.insert(0, os.path.join(HERE, 'stubs'))
sys.path.insert(0, os.path.join(ROOT, '.github', 'scripts'))

package = types.ModuleType('cambridge_addon')
package.__path__ = [ROOT]
sys.modules['cambridge_addon'] = package


@pytest.fixture
def addon_dir(tmp_path, monkeypatch):
    """Point the add-on's data folder (user_files) at a temporary folder.

    Anki may load the add-on straight from this checkout, so tests must never
    touch the real user_files.
    """
    import cambridge_addon.utils as utils
    monkeypatch.setattr(utils, 'get_addon_dir', lambda: str(tmp_path))
    return tmp_path
