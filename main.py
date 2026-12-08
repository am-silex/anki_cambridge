from aqt import mw
from aqt.qt import QAction, QMenu

from ._names import CREATE_NEW_NOTES_SHORTCUT
from .gui import look_up_word, open_settings
from .ui_common import addon_icon
from .wordlist_import import import_wordlists


def _action(menu, text, handler, tooltip, shortcut=None):
    action = QAction(text, mw)
    action.setStatusTip(tooltip)
    action.setToolTip(tooltip)
    if shortcut:
        action.setShortcut(shortcut)
    action.triggered.connect(lambda _checked=False: handler())
    menu.addAction(action)
    return action


# Tools > Cambridge Dictionary
mw.cambridge_menu = QMenu("&Cambridge Dictionary", mw)
mw.cambridge_menu.setIcon(addon_icon())
mw.cambridge_menu.setToolTipsVisible(True)
mw.form.menuTools.addSeparator()
mw.form.menuTools.addMenu(mw.cambridge_menu)

_action(mw.cambridge_menu, "&Add Word…", look_up_word,
        "Look up a word, phrase or link and choose definitions to add as notes.", CREATE_NEW_NOTES_SHORTCUT)
_action(mw.cambridge_menu, "&Import from My Wordlists", import_wordlists,
        "Add the words saved in your Cambridge wordlists and remove them from the lists.")
mw.cambridge_menu.addSeparator()
_action(mw.cambridge_menu, "&Settings…", open_settings,
        "Account, deck, pronunciation and wordlist settings.")

# "Config" button in Tools > Add-ons opens our settings window
mw.addonManager.setConfigAction(__name__.split('.')[0], open_settings)
