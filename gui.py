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

import re
from html import escape
from urllib.parse import quote

from aqt import mw
from aqt.operations import QueryOp
from aqt.qt import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame,
                    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPixmap, QPushButton,
                    QScrollArea, QSizePolicy, Qt, QToolButton, QVBoxLayout, QWidget, pyqtSignal)
from aqt.sound import av_player
from aqt.utils import openLink, restoreGeom, saveGeom, showWarning, tooltip

from .Cambridge import CDDownloader, merge_wordlists
from ._names import BASE_URL
from .sign_in import sign_in
from .ui_common import ADDON_TITLE, MUTED, addon_icon, explain_wordlist_error, setup_dialog, show_error
from .utils import add_notes, download_url_pictures, get_config, imported_index, plural, update_config

__all__ = ['addon_icon', 'look_up_word', 'open_settings']


# ======================================================================
# Look up a word
# ======================================================================

class LookupDialog(QDialog):
    """Ask for a word, phrase or Cambridge Dictionary link."""

    def __init__(self, parent=None):
        super().__init__(parent or mw)
        setup_dialog(self, 'Add from Cambridge Dictionary')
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
        .failure(lambda e: show_error(parent, e)) \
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
        setup_dialog(self, '{} – {}'.format(headword, ADDON_TITLE))
        imported = imported_index(mw.col)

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
            duplicate = entry in imported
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
        setup_dialog(self, 'Cambridge Dictionary Settings')
        self.setMinimumWidth(540)
        self.config = get_config()
        self._closed = False
        self._updating_ticks = False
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
        note = QLabel('Only needed for your wordlists.')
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
        deck_names = sorted(d.name for d in mw.col.decks.all_names_and_ids(skip_empty_default=True,
                                                                           include_filtered=False))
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
        wordlists = QGroupBox('Wordlists')
        wl_layout = QVBoxLayout(wordlists)
        top_row = QHBoxLayout()
        self.tick_all = QCheckBox('Import from all lists')
        self.tick_all.setTristate(False)
        self.tick_all.clicked.connect(self._tick_all_clicked)
        top_row.addWidget(self.tick_all)
        top_row.addStretch()
        self.find_button = QPushButton('Find my wordlists')
        self.find_button.setAutoDefault(False)
        self.find_button.setToolTip('Load the wordlists of your Cambridge account.')
        self.find_button.clicked.connect(lambda: self._discover(quiet=False))
        top_row.addWidget(self.find_button)
        wl_layout.addLayout(top_row)

        self.wordlist_list = QListWidget()
        self.wordlist_list.setMinimumHeight(120)
        for wordlist in self.config['wordlists']:
            self._add_wordlist_item(wordlist)
        self.wordlist_list.itemChanged.connect(self._sync_tick_all)
        wl_layout.addWidget(self.wordlist_list)
        self.discover_status = QLabel()
        self.discover_status.setStyleSheet(MUTED)
        self.discover_status.setWordWrap(True)
        wl_layout.addWidget(self.discover_status)

        add_row = QHBoxLayout()
        self.wordlist_edit = QLineEdit()
        self.wordlist_edit.setPlaceholderText('Add another list by link or ID (e.g. a community wordlist)')
        self.wordlist_edit.setClearButtonEnabled(True)
        self.wordlist_edit.returnPressed.connect(self._add_wordlist)
        add_row.addWidget(self.wordlist_edit, 1)
        add_button = QPushButton('Add')
        add_button.setAutoDefault(False)
        add_button.clicked.connect(self._add_wordlist)
        add_row.addWidget(add_button)
        self.remove_button = QPushButton('Remove')
        self.remove_button.setAutoDefault(False)
        self.remove_button.setToolTip('Remove a list added by link. Your own lists stay: untick them instead.')
        self.remove_button.clicked.connect(self._remove_wordlist)
        add_row.addWidget(self.remove_button)
        wl_layout.addLayout(add_row)
        wl_hint = QLabel('Ticked lists are used by Tools > Cambridge Dictionary > Import from My Wordlists. '
                         'Imported words are removed from the lists.')
        wl_hint.setStyleSheet(MUTED)
        wl_hint.setWordWrap(True)
        wl_layout.addWidget(wl_hint)
        self.wordlist_list.currentItemChanged.connect(lambda *_: self._update_remove_button())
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
        self._sync_tick_all()
        self._update_remove_button()
        if self._cookie():
            # Keep the list of your wordlists up to date whenever settings are opened
            self._discover(quiet=True)

    # --- account

    def _cookie(self):
        return self.cookie_edit.text().strip()

    def _toggle_cookie(self, shown):
        self.show_cookie.setText('Advanced ▾' if shown else 'Advanced ▸')
        self.cookie_edit.setVisible(shown)

    def _update_status(self):
        signed_in = bool(self._cookie())
        self.status_label.setText('✔ Signed in' if signed_in else 'Not signed in')
        self.sign_out_button.setEnabled(signed_in)
        self.find_button.setEnabled(signed_in)
        if not signed_in:
            self.discover_status.setText('Sign in to find your wordlists automatically.')

    def _set_cookie(self, cookie):
        self.cookie_edit.setText(cookie)

    def _sign_in(self):
        cookie = sign_in(self)
        if not cookie:
            return
        self._set_cookie(cookie)
        tooltip('Signed in to Cambridge Dictionary', parent=self)
        self._discover(quiet=False)

    # --- wordlists

    def _add_wordlist_item(self, wordlist):
        item = QListWidgetItem()
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked if wordlist.get('selected') else Qt.CheckState.Unchecked)
        item.setData(Qt.ItemDataRole.UserRole, dict(wordlist))
        self._refresh_item_text(item)
        self.wordlist_list.addItem(item)
        return item

    def _refresh_item_text(self, item):
        wordlist = item.data(Qt.ItemDataRole.UserRole)
        text = wordlist['name']
        if wordlist.get('count') is not None:
            text += '  ·  ' + plural(wordlist['count'], 'word')
        if not wordlist.get('mine'):
            text += '  ·  added by link'
        item.setText(text)
        item.setToolTip('{}plus/wordlist/{}'.format(BASE_URL, wordlist['id']))

    def _items(self):
        return [self.wordlist_list.item(i) for i in range(self.wordlist_list.count())]

    def _current_wordlists(self):
        result = []
        for item in self._items():
            wordlist = dict(item.data(Qt.ItemDataRole.UserRole))
            wordlist['selected'] = item.checkState() == Qt.CheckState.Checked
            result.append(wordlist)
        return result

    def _set_wordlists(self, wordlists):
        self._updating_ticks = True
        self.wordlist_list.clear()
        for wordlist in wordlists:
            self._add_wordlist_item(wordlist)
        self._updating_ticks = False
        self._sync_tick_all()
        self._update_remove_button()

    def _tick_all_clicked(self, checked):
        self._updating_ticks = True
        for item in self._items():
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self._updating_ticks = False
        self._sync_tick_all()

    def _sync_tick_all(self, *_args):
        if self._updating_ticks:
            return
        items = self._items()
        ticked = sum(item.checkState() == Qt.CheckState.Checked for item in items)
        self.tick_all.setEnabled(bool(items))
        self.tick_all.setChecked(bool(items) and ticked == len(items))
        self.tick_all.setText('Import from all lists' if not items else
                              'Import from all lists ({} of {} ticked)'.format(ticked, len(items)))

    def _discover(self, quiet):
        cookie = self._cookie()
        if not cookie:
            return
        self.find_button.setEnabled(False)
        self.discover_status.setText('Looking for your wordlists on Cambridge Dictionary…')

        def op(_col):
            return CDDownloader(cookie).fetch_my_wordlists()

        def success(found):
            if self._closed:
                return
            self.find_button.setEnabled(True)
            before = {w['id'] for w in self._current_wordlists()}
            merged = merge_wordlists(self._current_wordlists(), found)
            self._set_wordlists(merged)
            added = [w for w in merged if w['id'] not in before]
            if not found:
                self.discover_status.setText('No wordlists found on your account. If you have some, '
                                             'your sign-in may have expired: sign in again.')
            else:
                self.discover_status.setText('{} on your account{}.'.format(
                    plural(len(found), 'wordlist'),
                    ' ({} new, ticked)'.format(len(added)) if added else ''))

        def failure(error):
            if self._closed:
                return
            self.find_button.setEnabled(True)
            self.discover_status.setText("Couldn't load your wordlists: {}".format(error))
            if not quiet:
                show_error(self, explain_wordlist_error(error))

        op_ = QueryOp(parent=self, op=op, success=success).failure(failure).without_collection()
        if not quiet:
            op_ = op_.with_progress('Looking for your wordlists…')
        op_.run_in_background()

    def _add_wordlist(self):
        wordlist_id = _wordlist_id(self.wordlist_edit.text())
        if not wordlist_id:
            showWarning('Paste a wordlist link (…/plus/wordlist/12345678_name) or its number.',
                        parent=self, title=ADDON_TITLE)
            return
        if wordlist_id not in {w['id'] for w in self._current_wordlists()}:
            item = self._add_wordlist_item({'id': wordlist_id, 'name': wordlist_id, 'count': None,
                                            'mine': False, 'selected': True})
            self.wordlist_list.setCurrentItem(item)
            self._sync_tick_all()
        self.wordlist_edit.clear()

    def _update_remove_button(self):
        item = self.wordlist_list.currentItem()
        self.remove_button.setEnabled(bool(item) and not item.data(Qt.ItemDataRole.UserRole).get('mine'))

    def _remove_wordlist(self):
        row = self.wordlist_list.currentRow()
        if row >= 0:
            self.wordlist_list.takeItem(row)
            self._sync_tick_all()

    # --- closing

    def accept(self):
        self.config['cookie'] = self._cookie()
        self.config['deck'] = self.deck_combo.currentText().strip() or self.config['deck']
        self.config['pronunciation_uk'] = self.cb_uk.isChecked()
        self.config['pronunciation_us'] = self.cb_us.isChecked()
        self.config['wordlists'] = self._current_wordlists()
        update_config(self.config)
        super().accept()

    def done(self, result):
        self._closed = True
        super().done(result)


def open_settings(parent=None):
    SettingsDialog(parent).exec()
