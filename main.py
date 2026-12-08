from aqt import mw
from aqt.qt import QAction, QDialog, QMenu
from aqt.utils import tooltip

from ._names import CREATE_NEW_NOTES_SHORTCUT
from .gui import AddonConfigWindow, LinkDialogue, WordDefDialogue, WParseSavedWL
from .utils import add_word


def ask_user_for_link():
    window = LinkDialogue(mw)
    if window.exec() != QDialog.DialogCode.Accepted:
        return
    downloader = window.downloader
    if len(downloader.word_data) == 1:
        # Only one definition: nothing to choose from
        add_word(downloader.word_data[0])
        tooltip('Added 1 note', parent=mw)
        return
    WordDefDialogue(downloader.word_data, downloader.word).exec()


def open_main_windows_addon():
    AddonConfigWindow().exec()


def parse_saved_wl():
    mw.wl_parser = WParseSavedWL()
    mw.wl_parser.parse()


mw.edit_cambridge_submenu = QMenu("&Cambridge Dictionary", mw)
mw.form.menuEdit.addSeparator()
mw.form.menuEdit.addMenu(mw.edit_cambridge_submenu)

# Single word
mw.create_notes_from_link_action = QAction("Create new note(s) from link", mw)
mw.create_notes_from_link_action.setToolTip("Fetch word definitions from provided link.")
mw.create_notes_from_link_action.setShortcut(CREATE_NEW_NOTES_SHORTCUT)
mw.create_notes_from_link_action.triggered.connect(ask_user_for_link)
mw.edit_cambridge_submenu.addAction(mw.create_notes_from_link_action)

# Word list - saved
mw.parse_saved_wl_action = QAction("Fetch new words from user wordlists", mw)
mw.parse_saved_wl_action.setToolTip("Fetch new words from user wordlists")
mw.parse_saved_wl_action.triggered.connect(parse_saved_wl)
mw.edit_cambridge_submenu.addAction(mw.parse_saved_wl_action)

# Addon settings
mw.edit_cambridge_submenu.addSeparator()
mw.open_main_windows_action = QAction("Cambridge Addon", mw)
mw.open_main_windows_action.setToolTip("Open Cambridge Addon main window.")
mw.open_main_windows_action.triggered.connect(open_main_windows_addon)
mw.edit_cambridge_submenu.addAction(mw.open_main_windows_action)

# "Config" button in Tools > Add-ons opens our settings window
mw.addonManager.setConfigAction(__name__.split('.')[0], open_main_windows_addon)
