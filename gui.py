# -*- mode: python ; coding: utf-8 -*-
#
# License: GNU AGPL, version 3 or later;
# http://www.gnu.org/copyleft/agpl.html
"""
Dialogs and background flows of the Cambridge Dictionary add-on.

Network work runs in QueryOps (Anki's background tasks with a progress
window); notes are added with a CollectionOp, so they can be undone and the
main window refreshes by itself.
"""

import os
import re
from concurrent.futures import ThreadPoolExecutor
from html import escape
from urllib.parse import quote

from aqt import mw
from aqt.operations import QueryOp
from aqt.qt import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame,
                    QGroupBox, QHBoxLayout, QIcon, QLabel, QLineEdit, QListWidget, QPixmap, QPushButton,
                    QScrollArea, QSizePolicy, Qt, QToolButton, QUrl, QVBoxLayout, QWebEnginePage,
                    QWebEngineProfile, QWebEngineView, QWidget, pyqtSignal)
from aqt.sound import av_player
from aqt.utils import disable_help_button, openLink, restoreGeom, saveGeom, showInfo, showWarning, tooltip

# aqt.qt doesn't re-export QNetworkCookie
from PyQt6.QtNetwork import QNetworkCookie

from .Cambridge import CambridgeError, CDDownloader
from ._names import AUTH_URL, BASE_URL
from .utils import (add_notes, download_url_pictures, existing_definitions, get_addon_dir, get_config, plural,
                    update_config)

ADDON_TITLE = 'Cambridge Dictionary'
MUTED = 'color: #888;'


def addon_icon():
    return QIcon(os.path.join(get_addon_dir(), 'icons', 'cambridge_icon.png'))


def _setup_dialog(dialog, title):
    dialog.setWindowTitle(title)
    dialog.setWindowIcon(addon_icon())
    disable_help_button(dialog)


def _show_error(parent, error):
    showWarning(str(error), parent=parent, title=ADDON_TITLE)


# ======================================================================
# Look up a word
# ======================================================================

class LookupDialog(QDialog):
    """Ask for a word, phrase or Cambridge Dictionary link."""

    def __init__(self, parent=None):
        super().__init__(parent or mw)
        _setup_dialog(self, 'Add from Cambridge Dictionary')
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel('Word, phrase or Cambridge Dictionary link:'))
        self.edit = QLineEdit()
        self.edit.setPlaceholderText('e.g. elephant, give up, or ' + BASE_URL + 'dictionary/english/…')
        self.edit.setClearButtonEnabled(True)
        layout.addWidget(self.edit)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_button.setText('Look up')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.edit.textChanged.connect(lambda text: self.ok_button.setEnabled(bool(text.strip())))
        clipboard = QApplication.clipboard().text().strip()
        if clipboard.startswith(BASE_URL) and '\n' not in clipboard:
            self.edit.setText(clipboard)
            self.edit.selectAll()
        self.ok_button.setEnabled(bool(self.query()))
        self.edit.setFocus()

    def query(self):
        return self.edit.text().strip()


def look_up_word(parent=None):
    parent = parent or mw
    dialog = LookupDialog(parent)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    query = dialog.query()
    if '://' in query and not query.startswith(BASE_URL):
        showWarning('Only links to {} are supported.'.format(BASE_URL), parent=parent, title=ADDON_TITLE)
        return
    cookie = get_config()['cookie']

    def op(_col):
        downloader = CDDownloader(cookie)
        if '://' in query:
            downloader.user_url = query
        else:
            downloader.word = query
        downloader.get_word_defs()
        return downloader

    def success(downloader):
        if not downloader.word_data:
            showWarning('No definitions found for “{}”.'.format(query), parent=parent, title=ADDON_TITLE)
            return
        DefinitionPicker(downloader, parent).exec()

    QueryOp(parent=parent, op=op, success=success) \
        .failure(lambda e: _show_error(parent, e)) \
        .without_collection() \
        .with_progress('Looking up “{}”…'.format(query)) \
        .run_in_background()


# ======================================================================
# Choose definitions
# ======================================================================

class ClickableLabel(QLabel):
    clicked = pyqtSignal()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and not self.hasSelectedText():
            self.clicked.emit()
        super().mouseReleaseEvent(event)


def _guide_word(general):
    """'draw verb (PULL/PULL IN)' -> 'PULL/PULL IN'."""
    match = re.search(r'\(([^()]*)\)\s*$', general or '')
    return match.group(1) if match else ''


class DefinitionPicker(QDialog):
    """Let the user choose which definitions become notes."""

    GEOMETRY_KEY = 'cambridge_definition_picker'

    def __init__(self, downloader, parent=None):
        super().__init__(parent or mw)
        self.entries = downloader.word_data
        self.checks = []
        headword = self.entries[0].word_title if self.entries else downloader.word
        _setup_dialog(self, '{} – {}'.format(headword, ADDON_TITLE))
        existing = existing_definitions(mw.col)

        layout = QVBoxLayout(self)

        # Header: headword, link to the website, selection shortcuts
        header = QHBoxLayout()
        title = QLabel('<span style="font-size: 18pt; font-weight: bold;">{}</span>'.format(escape(headword)))
        header.addWidget(title)
        header.addStretch()
        page_url = downloader.user_url or (downloader.url + quote(downloader.word.replace("'", '-')))
        open_link = QLabel('<a href="{}">Open in browser</a>'.format(escape(page_url, quote=True)))
        open_link.linkActivated.connect(openLink)
        header.addWidget(open_link)
        layout.addLayout(header)

        select_row = QHBoxLayout()
        for text, state in (('Select all', True), ('Select none', False)):
            button = QPushButton(text)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, s=state: self._select_all(s))
            select_row.addWidget(button)
        select_row.addStretch()
        layout.addLayout(select_row)

        # Definitions, grouped by dictionary and entry
        content = QWidget()
        content_layout = QVBoxLayout(content)
        group_layout = None
        current_dictionary = current_head = None
        for entry in self.entries:
            if group_layout is None or entry.word_dictionary != current_dictionary:
                # '&' would be read as a keyboard-shortcut marker
                group = QGroupBox((entry.word_dictionary or ADDON_TITLE).replace('&', '&&'))
                group_layout = QVBoxLayout(group)
                content_layout.addWidget(group)
                current_dictionary, current_head = entry.word_dictionary, None
            head = (entry.word_title, entry.word_part_of_speech, entry.word_pro_uk, entry.word_pro_us)
            if head != current_head:
                if current_head is not None:
                    group_layout.addWidget(self._separator())
                group_layout.addLayout(self._entry_header(entry))
                current_head = head
            duplicate = (entry.word_title, entry.word_specific) in existing
            group_layout.addWidget(self._definition_row(entry, duplicate))
        content_layout.addStretch()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        layout.addWidget(scroll)

        hint = QLabel('Definitions marked “already added” are in your collection and unchecked.')
        hint.setStyleSheet(MUTED)
        hint.setVisible(any(cb.property('duplicate') for cb, _ in self.checks))
        layout.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.add_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        # A single new definition is pre-selected
        if len(self.checks) == 1 and not self.checks[0][0].property('duplicate'):
            self.checks[0][0].setChecked(True)
        self._update_count()

        self.resize(760, 640)
        restoreGeom(self, self.GEOMETRY_KEY)

    def _separator(self):
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFrameShadow(QFrame.Shadow.Sunken)
        return line

    def _entry_header(self, entry):
        row = QHBoxLayout()
        pron = ' &nbsp; '.join(escape(p) for p in (entry.word_pro_uk, entry.word_pro_us) if p)
        label = QLabel('<b>{}</b> <i>{}</i> &nbsp; <span style="{}">{}</span>'.format(
            escape(entry.word_title), escape(entry.word_part_of_speech), MUTED, pron))
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(label)
        for region, media in (('UK', entry.word_uk_media), ('US', entry.word_us_media)):
            if media:
                button = QToolButton()
                button.setText('▶ ' + region)
                button.setToolTip('Play {} pronunciation'.format(region))
                button.clicked.connect(lambda _checked=False, m=media: av_player.play_file(m))
                row.addWidget(button)
        row.addStretch()
        return row

    def _definition_row(self, entry, duplicate):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(12, 2, 0, 2)

        checkbox = QCheckBox()
        checkbox.setProperty('duplicate', duplicate)
        checkbox.toggled.connect(self._update_count)
        layout.addWidget(checkbox, 0, Qt.AlignmentFlag.AlignTop)

        meta = ' '.join(escape(m) for m in (_guide_word(entry.word_general), entry.word_specific_gram,
                                            entry.usage) if m)
        html = ''
        if meta:
            html += '<span style="{}">{}</span> '.format(MUTED, meta)
        html += escape(entry.word_specific)
        if duplicate:
            html += ' <span style="color: #c77d00;">· already added</span>'
        if entry.word_examples:
            html += '<br><i style="{}">{}</i>'.format(MUTED, escape(entry.word_examples[0]))
            if len(entry.word_examples) > 1:
                html += ' <span style="{}">(+{} more)</span>'.format(MUTED, len(entry.word_examples) - 1)
        label = ClickableLabel(html)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.RichText)
        label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        label.clicked.connect(checkbox.toggle)
        layout.addWidget(label, 1)

        if entry.word_image:
            pixmap = QPixmap(entry.word_image)
            if not pixmap.isNull():
                picture = ClickableLabel()
                picture.setPixmap(pixmap.scaled(72, 72, Qt.AspectRatioMode.KeepAspectRatio,
                                                Qt.TransformationMode.SmoothTransformation))
                picture.setToolTip('This definition has a picture')
                picture.clicked.connect(checkbox.toggle)
                layout.addWidget(picture, 0, Qt.AlignmentFlag.AlignTop)

        self.checks.append((checkbox, entry))
        return row

    def _select_all(self, state):
        for checkbox, _entry in self.checks:
            checkbox.setChecked(state and not checkbox.property('duplicate'))

    def selected(self):
        return [entry for checkbox, entry in self.checks if checkbox.isChecked()]

    def _update_count(self):
        count = len(self.selected())
        self.add_button.setText('Add {}'.format(plural(count, 'note')) if count else 'Add')
        self.add_button.setEnabled(count > 0)

    def accept(self):
        add_notes(mw, self.selected())
        super().accept()

    def done(self, result):
        saveGeom(self, self.GEOMETRY_KEY)
        super().done(result)


# ======================================================================
# Import words from Cambridge wordlists
# ======================================================================

def import_wordlists(parent=None):
    parent = parent or mw
    config = get_config()
    if not config['cookie'] or not config['wordlist_ids']:
        showInfo('To import your wordlists, sign in and add your wordlist IDs in the add-on settings first.',
                 parent=parent, title=ADDON_TITLE)
        open_settings(parent)
        return
    cookie = config['cookie']

    def report(done, total):
        mw.taskman.run_on_main(lambda: mw.progress.update(
            label='Downloading words: {} of {}'.format(done, total), value=done, max=total))

    def fetch(_col):
        downloader = CDDownloader(cookie)
        for wordlist_id in config['wordlist_ids']:
            downloader.fetch_wordlist_entries(wordlist_id)
        wordlist = list(downloader.wordlist)

        def fetch_one(wl_entry):
            word_downloader = CDDownloader(cookie)
            word_downloader.user_url = wl_entry.word_url
            word_downloader.get_word_defs()
            return wl_entry, word_downloader.find_word_by_wl_entry(wl_entry)

        found, unmatched = [], []
        with ThreadPoolExecutor(max_workers=4) as pool:
            for done, (wl_entry, word) in enumerate(pool.map(fetch_one, wordlist), start=1):
                (found if word else unmatched).append((wl_entry, word))
                report(done, len(wordlist))
        return found, unmatched

    def fetched(result):
        found, unmatched = result
        if not found:
            message = 'No new words in your wordlists.'
            if unmatched:
                message = ('{} in your wordlists could not be matched to a dictionary definition '
                           'and {} left in the wordlist.').format(plural(len(unmatched), 'word'),
                                                                  'was' if len(unmatched) == 1 else 'were')
            showInfo(message, parent=parent, title=ADDON_TITLE)
            return
        # Remove words from the wordlists only after their notes were added
        add_notes(parent, [word for _wl, word in found],
                  on_done=lambda count, deck: remove_from_wordlists(parent, found, unmatched, deck))

    QueryOp(parent=parent, op=fetch, success=fetched) \
        .failure(lambda e: _show_error(parent, _explain_wordlist_error(e))) \
        .without_collection() \
        .with_progress('Reading your Cambridge wordlists…') \
        .run_in_background()


def remove_from_wordlists(parent, found, unmatched, deck):
    cookie = get_config()['cookie']

    def op(_col):
        downloader = CDDownloader(cookie)
        for wl_entry, _word in found:
            downloader.delete_word_from_wordlist(wl_entry)

    def success(_result):
        message = 'Imported {} into “{}” and removed them from your wordlists.'.format(
            plural(len(found), 'word'), deck)
        if unmatched:
            message += '\n\n{} could not be matched to a definition and stayed in your wordlists.'.format(
                plural(len(unmatched), 'word'))
        showInfo(message, parent=parent, title=ADDON_TITLE)

    QueryOp(parent=parent, op=op, success=success) \
        .failure(lambda e: _show_error(parent, 'The words were imported, but removing them from your wordlists '
                                               'failed:\n\n' + _explain_wordlist_error(e))) \
        .without_collection() \
        .with_progress('Removing imported words from your wordlists…') \
        .run_in_background()


def _explain_wordlist_error(error):
    err = str(error)
    if not isinstance(error, CambridgeError):
        return err
    if "HTTP Error 401" in err or "HTTP Error 403" in err or "Not signed in" in err:
        return ("Cambridge Dictionary didn't accept your sign-in. Sign in again in the add-on settings. "
                "(Words can't be removed from community wordlists.)\n\n" + err)
    if "HTTP Error 404" in err:
        return "Wordlist not found. Check the wordlist IDs in the add-on settings.\n\n" + err
    if "HTTP Error 5" in err:
        return ("Cambridge Dictionary refused the request. Try again in a few minutes; if it keeps happening, "
                "your sign-in may have expired, so sign in again in the add-on settings.\n\n" + err)
    return "Couldn't connect to Cambridge Dictionary. Check your internet connection.\n\n" + err


# ======================================================================
# Settings
# ======================================================================

def _wordlist_id(text):
    """Accept a bare ID or a wordlist link like .../plus/wordlist/21215803_my-list."""
    text = text.strip()
    match = re.search(r'wordlist/(\d+)', text)
    if match:
        return match.group(1)
    return text if text.isdigit() else ''


class SettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent or mw)
        _setup_dialog(self, 'Cambridge Dictionary Settings')
        self.setMinimumWidth(520)
        self.config = get_config()
        layout = QVBoxLayout(self)

        # --- Account
        account = QGroupBox('Cambridge account')
        account_layout = QVBoxLayout(account)
        status_row = QHBoxLayout()
        self.status_label = QLabel()
        status_row.addWidget(self.status_label, 1)
        self.sign_in_button = QPushButton('Sign in…')
        self.sign_in_button.setAutoDefault(False)
        self.sign_in_button.clicked.connect(self._sign_in)
        status_row.addWidget(self.sign_in_button)
        self.sign_out_button = QPushButton('Sign out')
        self.sign_out_button.setAutoDefault(False)
        self.sign_out_button.clicked.connect(lambda: self._set_cookie(''))
        status_row.addWidget(self.sign_out_button)
        account_layout.addLayout(status_row)
        note = QLabel('Only needed for importing your wordlists.')
        note.setStyleSheet(MUTED)
        account_layout.addWidget(note)

        cookie_row = QHBoxLayout()
        self.show_cookie = QToolButton()
        self.show_cookie.setText('Advanced ▸')
        self.show_cookie.setAutoRaise(True)
        self.show_cookie.setCheckable(True)
        cookie_row.addWidget(self.show_cookie)
        cookie_row.addStretch()
        account_layout.addLayout(cookie_row)
        self.cookie_edit = QLineEdit(self.config['cookie'])
        self.cookie_edit.setPlaceholderText('Cookie header copied from your browser')
        self.cookie_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.cookie_edit.setClearButtonEnabled(True)
        self.cookie_edit.setVisible(False)
        self.cookie_edit.textChanged.connect(self._update_status)
        account_layout.addWidget(self.cookie_edit)
        self.show_cookie.toggled.connect(self._toggle_cookie)
        layout.addWidget(account)

        # --- New notes
        notes = QGroupBox('New notes')
        form = QFormLayout(notes)
        self.deck_combo = QComboBox()
        self.deck_combo.setEditable(True)
        deck_names = sorted(d.name for d in mw.col.decks.all_names_and_ids(skip_empty_default=True, include_filtered=False))
        if self.config['deck'] not in deck_names:
            deck_names.insert(0, self.config['deck'])
        self.deck_combo.addItems(deck_names)
        self.deck_combo.setCurrentText(self.config['deck'])
        self.deck_combo.setToolTip('Type a new name to create a deck.')
        form.addRow('Deck:', self.deck_combo)
        pron_row = QHBoxLayout()
        self.cb_uk = QCheckBox('UK')
        self.cb_uk.setChecked(self.config['pronunciation_uk'])
        self.cb_us = QCheckBox('US')
        self.cb_us.setChecked(self.config['pronunciation_us'])
        pron_row.addWidget(self.cb_uk)
        pron_row.addWidget(self.cb_us)
        pron_row.addStretch()
        form.addRow('Pronunciation:', pron_row)
        layout.addWidget(notes)

        # --- Wordlists
        wordlists = QGroupBox('Wordlists to import')
        wl_layout = QVBoxLayout(wordlists)
        self.wordlist_list = QListWidget()
        self.wordlist_list.setMaximumHeight(110)
        for wordlist_id in self.config['wordlist_ids']:
            self.wordlist_list.addItem(str(wordlist_id))
        wl_layout.addWidget(self.wordlist_list)
        add_row = QHBoxLayout()
        self.wordlist_edit = QLineEdit()
        self.wordlist_edit.setPlaceholderText('Wordlist link or ID')
        self.wordlist_edit.setClearButtonEnabled(True)
        self.wordlist_edit.returnPressed.connect(self._add_wordlist)
        add_row.addWidget(self.wordlist_edit, 1)
        add_button = QPushButton('Add')
        add_button.setAutoDefault(False)
        add_button.clicked.connect(self._add_wordlist)
        add_row.addWidget(add_button)
        self.remove_button = QPushButton('Remove')
        self.remove_button.setAutoDefault(False)
        self.remove_button.clicked.connect(self._remove_wordlist)
        add_row.addWidget(self.remove_button)
        wl_layout.addLayout(add_row)
        wl_hint = QLabel('Open a wordlist on <a href="{0}">{0}</a> and paste its link here. '
                         'Imported words are removed from the wordlist.'.format(BASE_URL + 'plus/wordlist'))
        wl_hint.setStyleSheet(MUTED)
        wl_hint.setWordWrap(True)
        wl_hint.linkActivated.connect(openLink)
        wl_layout.addWidget(wl_hint)
        self.wordlist_list.currentRowChanged.connect(lambda row: self.remove_button.setEnabled(row >= 0))
        self.remove_button.setEnabled(False)
        layout.addWidget(wordlists)

        # --- Maintenance
        tools_row = QHBoxLayout()
        pictures_button = QPushButton('Download pictures for older notes')
        pictures_button.setAutoDefault(False)
        pictures_button.setToolTip('Replaces picture links in notes made by old versions of the add-on '
                                   'with the pictures themselves.')
        pictures_button.clicked.connect(lambda: download_url_pictures(self, CDDownloader(self.cookie_edit.text())))
        tools_row.addWidget(pictures_button)
        tools_row.addStretch()
        layout.addLayout(tools_row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._update_status()

    def _toggle_cookie(self, shown):
        self.show_cookie.setText('Advanced ▾' if shown else 'Advanced ▸')
        self.cookie_edit.setVisible(shown)

    def _update_status(self):
        signed_in = bool(self.cookie_edit.text().strip())
        self.status_label.setText('✔ Signed in' if signed_in else 'Not signed in')
        self.sign_out_button.setEnabled(signed_in)

    def _set_cookie(self, cookie):
        self.cookie_edit.setText(cookie)

    def _sign_in(self):
        window = SignInDialog(AUTH_URL, self)
        if window.exec() != QDialog.DialogCode.Accepted:
            return
        cookie = window.get_cookie()
        if not cookie:
            showWarning('Sign-in did not finish. Please try again.', parent=self, title=ADDON_TITLE)
            return
        self._set_cookie(cookie)
        tooltip('Signed in to Cambridge Dictionary', parent=self)

    def _add_wordlist(self):
        wordlist_id = _wordlist_id(self.wordlist_edit.text())
        if not wordlist_id:
            showWarning('Paste a wordlist link (…/plus/wordlist/12345678_name) or its number.',
                        parent=self, title=ADDON_TITLE)
            return
        existing = [self.wordlist_list.item(i).text() for i in range(self.wordlist_list.count())]
        if wordlist_id not in existing:
            self.wordlist_list.addItem(wordlist_id)
        self.wordlist_edit.clear()

    def _remove_wordlist(self):
        row = self.wordlist_list.currentRow()
        if row >= 0:
            self.wordlist_list.takeItem(row)

    def accept(self):
        self.config['cookie'] = self.cookie_edit.text().strip()
        self.config['deck'] = self.deck_combo.currentText().strip() or self.config['deck']
        self.config['pronunciation_uk'] = self.cb_uk.isChecked()
        self.config['pronunciation_us'] = self.cb_us.isChecked()
        self.config['wordlist_ids'] = [self.wordlist_list.item(i).text()
                                       for i in range(self.wordlist_list.count())]
        update_config(self.config)
        super().accept()


def open_settings(parent=None):
    SettingsDialog(parent).exec()


# ======================================================================
# Sign in
# ======================================================================

class SignInDialog(QDialog):
    """Embedded browser for signing in; collects the Cambridge cookies."""

    def __init__(self, user_url, parent=None):
        super().__init__(parent or mw)
        _setup_dialog(self, 'Sign in to Cambridge Dictionary')
        self.resize(900, 720)
        self.cookies = []
        self.webview = QWebEngineView()
        self.profile = QWebEngineProfile("storage", self.webview)
        self.profile.cookieStore().cookieAdded.connect(self.onCookieAdded)
        self.webpage = QWebEnginePage(self.profile, self.webview)
        self.webview.setPage(self.webpage)
        self.webview.urlChanged.connect(self.onUrlChanged)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.webview)
        self.webview.load(QUrl(user_url))

    def onCookieAdded(self, cookie):
        # Keep the latest value of each cookie
        self.cookies = [c for c in self.cookies if not c.hasSameIdentifier(cookie)]
        self.cookies.append(QNetworkCookie(cookie))

    def get_cookie(self):
        parts = []
        for c in self.cookies:
            if "cambridge.org" in str(c.domain()):
                parts.append(bytearray(c.name()).decode() + "=" + bytearray(c.value()).decode())
        return "; ".join(parts)

    def onUrlChanged(self, url):
        # Done once we're back on a dictionary page outside the sign-in flow
        # (third-party sign-in providers live on other hosts).
        if url.host() == 'dictionary.cambridge.org' and not url.path().startswith('/auth/'):
            self.accept()
