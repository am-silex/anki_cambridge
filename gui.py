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
                    QScrollArea, QSizePolicy, QTabWidget, Qt, QTimer, QToolButton, QVBoxLayout, QWidget, pyqtSignal)
from aqt.sound import av_player
from aqt.utils import openLink, restoreGeom, saveGeom, showWarning, tooltip

from .Cambridge import DEFAULT_DICTIONARIES, CDDownloader, cookie_username, merge_wordlists, page_of
from ._names import BASE_URL
from .sign_in import sign_in
from .ui_common import ADDON_TITLE, MUTED, addon_icon, explain_wordlist_error, setup_dialog, show_error
from .utils import (add_notes, checked_media_words, download_missing_media, get_config, imported_index,
                    lookup_dictionaries, plural, update_config)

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
    config = get_config()

    def op(_col):
        downloader = CDDownloader(config['cookie'])
        dictionaries, names = lookup_dictionaries(config)
        if dictionaries:
            # 'Open in browser' shows the first chosen dictionary
            downloader.url = '{}dictionary/{}/'.format(BASE_URL, page_of(dictionaries[0]))
        if '://' in query:
            downloader.user_url = query
        else:
            downloader.word = query
        downloader.get_word_defs(dictionaries, names)
        return downloader

    def success(downloader):
        if not downloader.word_data:
            where = ' in the dictionaries chosen in the add-on settings' if config['choose_dictionaries'] else ''
            showWarning('No definitions found for “{}”{}.'.format(query, where), parent=parent, title=ADDON_TITLE)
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
        if entry.word_translation:
            html += ' <b>→ {}</b>'.format(escape(entry.word_translation))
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
        # Tabs; each one scrolls on its own, so the dialog fits small screens.
        self._pages = []
        layout = self._new_page()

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
        dict_row = QHBoxLayout()
        self.choose_dictionaries = QCheckBox('Choose dictionaries')
        self.choose_dictionaries.setToolTip("Off: Cambridge's English dictionaries (Advanced Learner's, American, "
                                            'Business). On: pick from all Cambridge dictionaries, '
                                            'bilingual ones included.')
        dict_row.addWidget(self.choose_dictionaries)
        self.dictionaries_toggle = QToolButton()
        self.dictionaries_toggle.setCheckable(True)
        self.dictionaries_toggle.setAutoRaise(True)
        self.dictionaries_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.dictionaries_toggle.setToolTip('Show or hide the list of dictionaries')
        self.dictionaries_toggle.toggled.connect(self._show_dictionaries)
        dict_row.addWidget(self.dictionaries_toggle)
        self.dictionaries_status = QLabel()
        self.dictionaries_status.setStyleSheet(MUTED)
        dict_row.addWidget(self.dictionaries_status)
        dict_row.addStretch()
        form.addRow('Dictionaries:', dict_row)

        self.dictionaries_panel = QWidget()
        panel_layout = QVBoxLayout(self.dictionaries_panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        self.dictionaries_filter = QLineEdit()
        self.dictionaries_filter.setPlaceholderText('Filter, e.g. Russian')
        self.dictionaries_filter.setClearButtonEnabled(True)
        self.dictionaries_filter.textChanged.connect(self._filter_dictionaries)
        panel_layout.addWidget(self.dictionaries_filter)
        self.dictionaries_filter.setToolTip('Each ticked dictionary is one more page to download when you add a '
                                            'word. Bilingual dictionaries add the translation to the definition.')
        self.dictionary_list = QListWidget()
        self.dictionary_list.setFixedHeight(140)
        self.dictionary_list.setToolTip(self.dictionaries_filter.toolTip())
        self.dictionary_list.itemChanged.connect(self._dictionary_ticked)
        panel_layout.addWidget(self.dictionary_list)
        form.addRow(self.dictionaries_panel)

        self._dictionary_list_cache = list(self.config['dictionary_list'])
        self._chosen_dictionaries = list(self.config['dictionaries'])
        self.choose_dictionaries.setChecked(self.config['choose_dictionaries'])
        self.choose_dictionaries.toggled.connect(self._choose_dictionaries_toggled)
        if self.config['choose_dictionaries'] and self._dictionary_list_cache:
            self._fill_dictionary_list(self._dictionary_list_cache)
        self._show_dictionaries(False)
        self._update_dictionaries_status()
        layout.addWidget(notes)
        layout.addStretch()

        # --- Wordlists
        layout = self._new_page()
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
        layout.addWidget(wordlists, 1)

        # --- Pictures and audio
        layout = self._new_page()
        media = QGroupBox('Missing pictures and audio')
        media_layout = QVBoxLayout(media)
        media_text = QLabel('Looks up the words of your notes that have no picture or no audio on Cambridge '
                            'Dictionary, and adds the picture of their meaning and the pronunciation ticked under '
                            'General (UK/US), where Cambridge has them. Pictures and audio your notes already '
                            'have are never replaced. Notes from old versions of the add-on whose picture is a '
                            'web link get the picture stored in Anki.')
        media_text.setWordWrap(True)
        media_layout.addWidget(media_text)
        self.media_recheck = QCheckBox('Check words again that were already checked')
        self.media_recheck.setToolTip('Words are remembered once Cambridge was checked for them, and skipped '
                                      'next time. Tick this after changing the pronunciation setting, or to look '
                                      'for pictures Cambridge has added since.')
        media_layout.addWidget(self.media_recheck)
        media_row = QHBoxLayout()
        pictures_button = QPushButton('Download missing pictures and audio')
        pictures_button.setAutoDefault(False)
        pictures_button.clicked.connect(self._download_media)
        media_row.addWidget(pictures_button)
        media_row.addStretch()
        media_layout.addLayout(media_row)
        self.media_status = QLabel()
        self.media_status.setStyleSheet(MUTED)
        self.media_status.setWordWrap(True)
        media_layout.addWidget(self.media_status)
        media_hint = QLabel('Runs in the background with progress; Esc stops and keeps what was found. '
                            'Edit > Undo takes the changes back.')
        media_hint.setStyleSheet(MUTED)
        media_hint.setWordWrap(True)
        media_layout.addWidget(media_hint)
        layout.addWidget(media)
        layout.addStretch()
        self._update_media_status()

        self.tabs = QTabWidget()
        for page, name in zip(self._pages, ('General', 'Wordlists', 'Pictures && audio')):  # && shows one &
            self.tabs.addTab(page, name)
        outer = QVBoxLayout(self)
        outer.addWidget(self.tabs, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

        self._update_status()
        self._sync_tick_all()
        self._update_remove_button()
        self._fit_to_screen()
        if self._cookie():
            # Keep the list of your wordlists up to date whenever settings are opened
            self._discover(quiet=True)

    # --- dictionaries

    def _choose_dictionaries_toggled(self, checked):
        if checked:
            # Fetch the current list from Cambridge each time this gets ticked
            self._load_dictionary_list()
        else:
            self.dictionaries_toggle.setChecked(False)
        self._update_dictionaries_status()

    def _load_dictionary_list(self):
        self.dictionaries_status.setText('Loading the list of Cambridge dictionaries…')

        def success(dictionaries):
            if self._closed:
                return
            self._dictionary_list_cache = dictionaries
            self._fill_dictionary_list(dictionaries)
            if self.choose_dictionaries.isChecked():
                self.dictionaries_toggle.setChecked(True)
            self._update_dictionaries_status()

        def failure(error):
            if self._closed:
                return
            if self._dictionary_list_cache:
                # Keep working with the list from last time
                self._fill_dictionary_list(self._dictionary_list_cache)
                if self.choose_dictionaries.isChecked():
                    self.dictionaries_toggle.setChecked(True)
                self._update_dictionaries_status()
                tooltip("Couldn't refresh the list of dictionaries: {}".format(error), parent=self)
            else:
                self.choose_dictionaries.setChecked(False)
                self.dictionaries_status.setText("Couldn't load the list of dictionaries: {}".format(error))

        QueryOp(parent=self, op=lambda _col: CDDownloader().fetch_dictionary_list(), success=success) \
            .failure(failure).without_collection().run_in_background()

    def _fill_dictionary_list(self, dictionaries):
        self.dictionary_list.blockSignals(True)
        self.dictionary_list.clear()
        known = {d['id'] for d in dictionaries}
        chosen = [d for d in self._chosen_dictionaries if d in known] or list(DEFAULT_DICTIONARIES)
        for dictionary in dictionaries:
            item = QListWidgetItem(dictionary['name'])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setData(Qt.ItemDataRole.UserRole, dictionary['id'])
            item.setCheckState(Qt.CheckState.Checked if dictionary['id'] in chosen else Qt.CheckState.Unchecked)
            self.dictionary_list.addItem(item)
        self.dictionary_list.blockSignals(False)
        self._chosen_dictionaries = chosen
        self._filter_dictionaries(self.dictionaries_filter.text())

    def _dictionary_items(self):
        return [self.dictionary_list.item(i) for i in range(self.dictionary_list.count())]

    def _dictionary_ticked(self, item):
        ticked = [i for i in self._dictionary_items() if i.checkState() == Qt.CheckState.Checked]
        if not ticked:
            # No dictionary at all would find nothing
            self.dictionary_list.blockSignals(True)
            item.setCheckState(Qt.CheckState.Checked)
            self.dictionary_list.blockSignals(False)
            tooltip('At least one dictionary has to stay ticked.', parent=self)
            return
        self._chosen_dictionaries = [i.data(Qt.ItemDataRole.UserRole) for i in ticked]
        self._update_dictionaries_status()

    def _filter_dictionaries(self, text):
        text = text.strip().lower()
        for item in self._dictionary_items():
            item.setHidden(bool(text) and text not in item.text().lower())

    def _show_dictionaries(self, shown):
        shown = shown and self.choose_dictionaries.isChecked() and self.dictionary_list.count() > 0
        if self.dictionaries_toggle.isChecked() != shown:
            self.dictionaries_toggle.setChecked(shown)
            return
        self.dictionaries_toggle.setArrowType(Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow)
        self.dictionaries_panel.setVisible(shown)
        if self.isVisible():
            self._fit_to_screen()
            QTimer.singleShot(0, self._fit_to_screen)

    def _new_page(self):
        """A scrolling tab page; returns the layout to fill."""
        content = QWidget()
        layout = QVBoxLayout(content)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        self._pages.append(scroll)
        return layout

    def _download_media(self):
        download_missing_media(self, recheck=self.media_recheck.isChecked(), on_done=self._update_media_status)

    def _update_media_status(self):
        count = len(checked_media_words())
        self.media_status.setText('{} already checked; skipped unless ticked above.'.format(plural(count, 'word'))
                                  if count else '')

    def _fit_to_screen(self):
        """As tall as the tallest tab needs, but never past the screen; the rest scrolls."""
        heights, widths = [], []
        for scroll in self._pages:
            content = scroll.widget()
            # A shown/hidden panel only reaches the outer layout on the next layout pass;
            # settle the group boxes now so the size below is the new one.
            for box in content.findChildren(QGroupBox):
                box.layout().invalidate()
                box.layout().activate()
                box.updateGeometry()
            content.layout().invalidate()
            content.layout().activate()
            heights.append(content.sizeHint().height())
            widths.append(content.sizeHint().width())
        chrome = self.sizeHint().height() - max(scroll.sizeHint().height() for scroll in self._pages)
        height = max(heights) + chrome + 4
        width = max(self.width(), self.minimumWidth(), max(widths) + 40)
        screen = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        title_bar = self.frameGeometry().height() - self.geometry().height() if self.isVisible() else 40
        height = min(height, screen.height() - max(title_bar, 30) - 8)
        self.resize(width, height)
        if self.isVisible():
            frame = self.frameGeometry()
            if frame.bottom() > screen.bottom():
                self.move(frame.left(), max(screen.top(), screen.bottom() - frame.height()))

    def _update_dictionaries_status(self):
        loaded = self.dictionary_list.count() > 0
        self.dictionaries_toggle.setEnabled(self.choose_dictionaries.isChecked() and loaded)
        if not self.choose_dictionaries.isChecked():
            self.dictionaries_status.setText("Cambridge's English dictionaries")
            self.dictionaries_status.setToolTip('')
        elif loaded:
            names = [i.text() for i in self._dictionary_items() if i.checkState() == Qt.CheckState.Checked]
            self.dictionaries_status.setText('{} of {} ticked'.format(len(names), len(self._dictionary_items())))
            self.dictionaries_status.setToolTip('\n'.join(names))

    # --- account

    def _cookie(self):
        return self.cookie_edit.text().strip()

    def _toggle_cookie(self, shown):
        self.show_cookie.setText('Advanced ▾' if shown else 'Advanced ▸')
        self.cookie_edit.setVisible(shown)

    def _update_status(self):
        cookie = self._cookie()
        signed_in = bool(cookie)
        name = cookie_username(cookie) if signed_in else ''
        self.status_label.setText(('✔ Signed in as ' + name if name else '✔ Signed in') if signed_in
                                  else 'Not signed in')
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
        # Keep the sign-in even if Settings is then closed with Cancel
        saved = get_config()
        saved['cookie'] = cookie
        update_config(saved)
        self.config['cookie'] = cookie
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
        self.config['choose_dictionaries'] = self.choose_dictionaries.isChecked() and bool(self._dictionary_list_cache)
        self.config['dictionaries'] = list(self._chosen_dictionaries)
        self.config['dictionary_list'] = list(self._dictionary_list_cache)
        self.config['wordlists'] = self._current_wordlists()
        update_config(self.config)
        super().accept()

    def done(self, result):
        self._closed = True
        super().done(result)


def open_settings(parent=None):
    SettingsDialog(parent).exec()
