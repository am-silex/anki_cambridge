"""Small helpers shared by the add-on's dialogs."""

import os

from aqt.qt import QIcon
from aqt.utils import disable_help_button, showWarning

from .Cambridge import CambridgeError
from .utils import get_addon_dir

ADDON_TITLE = 'Cambridge Dictionary'
MUTED = 'color: #888;'


def addon_icon():
    return QIcon(os.path.join(get_addon_dir(), 'icons', 'cambridge_icon.png'))


def setup_dialog(dialog, title):
    dialog.setWindowTitle(title)
    dialog.setWindowIcon(addon_icon())
    disable_help_button(dialog)


def show_error(parent, error):
    showWarning(str(error), parent=parent, title=ADDON_TITLE)


def explain_wordlist_error(error):
    err = str(error)
    if not isinstance(error, CambridgeError):
        return err
    if "HTTP Error 403" in err:
        return ("Cambridge Dictionary didn't allow this. Words can't be removed from community wordlists; "
                "for your own lists, sign in again in the add-on settings.\n\n" + err)
    if "HTTP Error 401" in err or "not signed in" in err.lower():
        return "Cambridge Dictionary didn't accept your sign-in. Sign in again in the add-on settings.\n\n" + err
    if "HTTP Error 404" in err:
        return "Wordlist not found. Check your wordlists in the add-on settings.\n\n" + err
    if "HTTP Error 5" in err:
        return ("Cambridge Dictionary refused the request. Try again in a few minutes; if it keeps happening, "
                "your sign-in may have expired, so sign in again in the add-on settings.\n\n" + err)
    if "Unexpected answer" in err:
        return err
    return "Couldn't connect to Cambridge Dictionary. Check your internet connection.\n\n" + err
