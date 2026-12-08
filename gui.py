# -*- mode: python ; coding: utf-8 -*-
#
# License: GNU AGPL, version 3 or later;
# http://www.gnu.org/copyleft/agpl.html
"""
Anki add-on to download card's fields with audio from Cambridge Dictionary

"""

import os
import queue
import traceback

from aqt import mw
from aqt.qt import (QCheckBox, QDialog, QDialogButtonBox, QFont, QGridLayout, QGroupBox, QHBoxLayout, QIcon,
                    QLabel, QLineEdit, QListWidget, QObject, QProgressBar, QPushButton,
                    QScrollArea, Qt, QThread, QUrl, QVBoxLayout, QWebEnginePage, QWebEngineProfile,
                    QWebEngineView, QWidget, pyqtSignal)
# aqt.qt doesn't re-export QNetworkCookie
from PyQt6.QtNetwork import QNetworkCookie
from aqt.utils import showInfo, showText, showWarning, tooltip

from .Cambridge import CambridgeError, CDDownloader
from ._names import AUTH_URL
from .utils import add_word, find_note_with_url_pictures, get_addon_dir, get_config, prepare_model, update_config

icons_dir = os.path.join(get_addon_dir(), 'icons')


# These are classes for GUI dialogues
class LinkDialogue(QDialog):
    """
    A Dialog to let the user edit the texts or change the language.
    """

    def __init__(self, parent=None):
        self.edit_word_head = None
        self.user_url = ''
        self.downloader = CDDownloader(get_config()['cookie'])
        QDialog.__init__(self, parent or mw)
        self.initUI()

    def initUI(self):
        """Build the dialog box."""

        self.setWindowTitle(('Anki – Download definitions'))
        self.setWindowIcon(QIcon(os.path.join(icons_dir, 'cambridge_icon.png')))
        layout = QVBoxLayout()
        self.setLayout(layout)
        self.edit_word_head = QLabel()

        self.edit_word_head.setText(('''<h4>Enter link for parsing</h4>'''))
        bold_font = QFont()
        bold_font.setBold(True)
        self.edit_word_head.setFont(bold_font)
        layout.addWidget(self.edit_word_head)

        self.link_editor = QLineEdit()
        self.link_editor.setPlaceholderText('https://dictionary.cambridge.org/dictionary/english/...')
        layout.addWidget(self.link_editor)

        dialog_buttons = QDialogButtonBox(self)
        dialog_buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        dialog_buttons.addButton(QDialogButtonBox.StandardButton.Ok)
        dialog_buttons.accepted.connect(self.get_word_definitions_from_link)
        dialog_buttons.rejected.connect(self.reject)
        layout.addWidget(dialog_buttons)
        self.link_editor.setFocus()

    def get_word_definitions_from_link(self):
        self.user_url = self.link_editor.text().strip()
        if not self.user_url:
            showWarning('Please provide a link to your word or phrase.', parent=self, title='Link is not provided')
            return
        if '://' not in self.user_url:
            # Allow typing just a word
            self.downloader.word = self.user_url
        else:
            self.downloader.user_url = self.user_url
        try:
            self.downloader.get_word_defs()
        except CambridgeError as e:
            showWarning(str(e), parent=self, title='Cambridge Dictionary')
            return
        if not self.downloader.word_data:
            showWarning('No definitions found for this link.', parent=self, title='Cambridge Dictionary')
            return
        self.accept()


class WordDefDialogue(QDialog):
    """
    A Dialog to let the user choosing defs to be added.
    """

    def __init__(self, word_data, word):
        self.word_data = word_data
        self.word = word
        self.selected_defs = []  # list of selected words (word_entry)
        self.l2_def = None
        self.model = prepare_model(mw.col)
        QDialog.__init__(self, mw)
        self.initUI()

    def initUI(self):
        """Build the dialog box."""

        self.setWindowTitle(self.word)
        self.setWindowIcon(QIcon(os.path.join(icons_dir, 'cambridge_icon.png')))

        dialog_layout = QVBoxLayout(self)
        scrollArea = QScrollArea()
        scrollArea.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        dialog_layout.addWidget(scrollArea)

        scroll_area_content = QWidget()
        scrollArea.setWidget(scroll_area_content)

        layout = QVBoxLayout(scroll_area_content)

        word_specific = ''
        word_part_of_speech = ''
        word_dictionary = ''
        # Looping through data structure
        for word_el in self.word_data:
            if word_dictionary != word_el.word_dictionary:
                row = 0
                gl = QGridLayout()
                gr = QGroupBox()
                gr.setTitle(word_el.word_dictionary)
                gr.setLayout(gl)
                word_dictionary = word_el.word_dictionary

            if word_dictionary == word_el.word_dictionary and word_part_of_speech != word_el.word_part_of_speech:
                row += 1
                word_title = QLabel('<h3>' + word_el.word_title + '</h3>')
                gl.addWidget(word_title, row, 0)
                word_gram = QLabel('<h4>' + word_el.word_part_of_speech + '</h4>')
                gl.addWidget(word_gram, row, 1)
                word_part_of_speech = word_el.word_part_of_speech

            row += 1
            word_specific = word_el.word_specific
            l2_def_check = QCheckBox(word_specific)
            l2_def_check.l2_def = word_specific
            l2_def_check.word = word_el
            l2_def_check.word_specific = word_specific
            l2_def_check.stateChanged.connect(self.toggle_def)
            gl.addWidget(l2_def_check, row, 0, 1, -1)
            self.l2_def = word_specific
            layout.addWidget(gr)

        dialog_buttons = QDialogButtonBox(self)
        dialog_buttons.addButton(QDialogButtonBox.StandardButton.SaveAll)
        dialog_buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        dialog_buttons.addButton(QDialogButtonBox.StandardButton.Ok)
        dialog_buttons.button(QDialogButtonBox.StandardButton.Ok).clicked.connect(self.create_selected_notes)
        dialog_buttons.button(QDialogButtonBox.StandardButton.Cancel).clicked.connect(self.reject)
        dialog_buttons.button(QDialogButtonBox.StandardButton.SaveAll).clicked.connect(self.save_all)
        dialog_layout.addWidget(dialog_buttons)

        scroll_area_content.adjustSize()  # required to get correct content area size
        scrollArea.verticalScrollBar().adjustSize()  # required to get the correct scrollbar size
        scrollArea.setMinimumWidth(scroll_area_content.size().width() + scrollArea.verticalScrollBar().width())

    def toggle_def(self, state):
        sender = self.sender()
        word_specific = sender.word_specific
        if self.sender():
            if word_specific in self.selected_defs:
                self.selected_defs.remove(word_specific)
            else:
                self.selected_defs.append(word_specific)

    def create_selected_notes(self):
        added = 0
        for wd_entry in self.word_data:
            if wd_entry.word_specific in self.selected_defs:
                add_word(wd_entry, self.model)
                added += 1
        tooltip('Added {} note(s)'.format(added), parent=mw)
        self.accept()

    def save_all(self):
        for wd_entry in self.word_data:
            add_word(wd_entry, self.model)
        tooltip('Added {} note(s)'.format(len(self.word_data)), parent=mw)
        self.accept()


class AddonConfigWindow(QDialog):
    """
    A Dialog to let the user to choose defs to be added.
    """

    def __init__(self):
        self.config = get_config()
        QDialog.__init__(self, mw)
        self.initUI()

    def initUI(self):
        self.setWindowTitle('Cambridge Addon Settings')
        self.setWindowIcon(QIcon(os.path.join(icons_dir, 'cambridge_icon.png')))
        layout = QVBoxLayout()
        self.setLayout(layout)

        auth_layout = QHBoxLayout()
        auth_label = QLabel()
        auth_label.setText('Authorization status:')
        auth_layout.addWidget(auth_label)
        self.auth_label_status = QLabel()
        self.auth_label_status.setText('<b>Signed in</b>' if self.config['cookie'] else 'Not signed in')
        auth_layout.addWidget(self.auth_label_status)
        auth_btn = QPushButton()
        auth_btn.setText('Sign in')
        auth_btn.clicked.connect(self.btn_auth_clicked)
        auth_layout.addWidget(auth_btn)
        layout.addLayout(auth_layout)

        # Cookie - for semi authorization
        h_layout = QHBoxLayout()
        h_label = QLabel()
        h_label.setText('Cookie:')
        h_layout.addWidget(h_label)
        h_layout.addStretch()
        self.editor_cookie = QLineEdit()
        self.editor_cookie.setClearButtonEnabled(True)
        self.editor_cookie.setText(self.config['cookie'] if self.config['cookie'] else '')
        h_layout.addWidget(self.editor_cookie, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(h_layout, Qt.AlignmentFlag.AlignTop)

        # Pronunciation UK
        h_layout = QHBoxLayout()
        h_label = QLabel()
        h_label.setText('Pronunciation UK:')
        h_layout.addWidget(h_label)
        h_layout.addStretch()
        self.cb_pronunciation_uk = QCheckBox()
        self.cb_pronunciation_uk.setChecked(
            self.config['pronunciation_uk'])
        h_layout.addWidget(self.cb_pronunciation_uk, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(h_layout, Qt.AlignmentFlag.AlignTop)

        # Pronunciation US
        h_layout = QHBoxLayout()
        h_label = QLabel()
        h_label.setText('Pronunciation US:')
        h_layout.addWidget(h_label)
        h_layout.addStretch()
        self.cb_pronunciation_us = QCheckBox()
        self.cb_pronunciation_us.setChecked(
            self.config['pronunciation_us'])
        h_layout.addWidget(self.cb_pronunciation_us, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(h_layout, Qt.AlignmentFlag.AlignTop)

        # word list IDs
        h_layout = QVBoxLayout()
        h_label = QLabel()
        # h_label.setText('Cookie:')
        # h_layout.addWidget(h_label)
        # h_layout.addStretch()
        self.wordlist_list = QListWidget()
        for wordlist_id in self.config['wordlist_ids']:
            self.wordlist_list.addItem(str(wordlist_id))
        self.wordlist_list.itemDoubleClicked.connect(self.wl_edit_row)
        h_layout.addWidget(self.wordlist_list)
        h_label = QLabel()
        h_label.setText('ID to add:')
        h_layout.addWidget(h_label)
        self.ledit_wl = QLineEdit()
        h_layout.addWidget(self.ledit_wl)
        btn_Add_WL = QPushButton()
        btn_Add_WL.setText('Add ID')
        btn_Add_WL.clicked.connect(self.wl_add)
        h_layout.addWidget(btn_Add_WL)
        layout.addLayout(h_layout, Qt.AlignmentFlag.AlignTop)

        # Find and fetch all pictures instead of links
        find_btn = QPushButton()
        find_btn.setText('Replace all URL with pictures in deck')
        find_btn.clicked.connect(self.find_and_fetch_pictures)
        layout.addWidget(find_btn)

        # Stretcher
        layout.addStretch()

        # Progress bar
        h_layout = QHBoxLayout()
        self.progress = QProgressBar(self)
        self.progress.setVisible(False)
        h_layout.addWidget(self.progress)
        layout.addLayout(h_layout)

        # Bottom buttons - Ok, Cancel
        btn_bottom_layout = QHBoxLayout()
        btn_bottom_layout.addStretch()
        btn_Ok = QPushButton()
        btn_Ok.setText('Ok')
        btn_bottom_layout.addWidget(btn_Ok, Qt.AlignmentFlag.AlignRight)
        btn_Cancel = QPushButton()
        btn_Cancel.setText('Cancel')
        btn_bottom_layout.addWidget(btn_Cancel, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(btn_bottom_layout)
        btn_Ok.clicked.connect(self.btn_Ok)
        btn_Cancel.clicked.connect(self.close)

    def find_and_fetch_pictures(self):
        self.progress.setVisible(True)
        find_note_with_url_pictures(self, CDDownloader(self.config['cookie']))
        self.progress.setVisible(False)
        tooltip('Pictures updated', parent=self)

    def btn_auth_clicked(self):
        auth_window = WebPageView(AUTH_URL, self)
        if auth_window.exec() != QDialog.DialogCode.Accepted:
            return
        cookie = auth_window.get_cookie()
        if not cookie:
            showWarning('No Cambridge cookie was received. Please try signing in again.', parent=self)
            return
        self.config['cookie'] = cookie
        update_config(self.config)
        self.editor_cookie.setText(cookie)
        self.auth_label_status.setText('<b>Signed in</b>')
        showInfo('Signed in successfully', parent=self)

    def btn_Ok(self):
        # Fill config dict with current settings and write them to file
        self.config['cookie'] = self.editor_cookie.text()
        self.config['pronunciation_uk'] = self.cb_pronunciation_uk.isChecked()
        self.config['pronunciation_us'] = self.cb_pronunciation_us.isChecked()
        wl = []
        for i in self.iterAllItems(self.wordlist_list):
            wl.append(i.text())
        self.config['wordlist_ids'] = wl
        update_config(self.config)
        self.close()

    def btn_Cancel(self):
        self.close()

    def wl_add(self):
        wordlist_id = self.ledit_wl.text().strip()
        if wordlist_id:
            self.wordlist_list.addItem(wordlist_id)
            self.ledit_wl.clear()

    def iterAllItems(self, iterable):
        for i in range(iterable.count()):
            yield iterable.item(i)

    def wl_edit_row(self):
        current_item = self.wordlist_list.currentItem()
        self.ledit_wl.setText(current_item.text())
        self.wordlist_list.takeItem(self.wordlist_list.currentRow())


class WParseSavedWL(QObject):
    def __init__(self):
        super(WParseSavedWL, self).__init__()
        self.config = get_config()
        self.word_to_fetch = '0'
        self.fetched = 0
        self.need_to_stop = False
        self.wordlist_queue = queue.Queue()

    def parse(self):
        if not self.config['wordlist_ids']:
            showInfo('Add your wordlist IDs in the Cambridge Addon settings first.')
            return
        if not self.config['cookie']:
            showInfo('Sign in to Cambridge Dictionary in the Cambridge Addon settings first.')
            return

        t = self.thread = FetchThread(0, True, self.wordlist_queue)
        t._event.connect(self.onEvent)
        t._add_word_event.connect(self.on_add_word)
        self.thread.start()

    def onEvent(self, evt, *args):
        if evt == 'spawn_other_threads':
            self.word_to_fetch = args[0]
            if self.word_to_fetch == '0':
                tooltip('No new words in your wordlists', parent=mw)
                return
            for n in range(1, 5):
                t = FetchThread(max_words=5, fetch_wordlist=False, wordlist_queue=self.wordlist_queue)
                t._event.connect(self.onEvent)
                t._add_word_event.connect(self.on_add_word)
                setattr(self, 'thread' + str(n), t)
                thread_to_start = getattr(self, 'thread' + str(n))
                thread_to_start.start()
        if evt == 'batch_completed':
            if self.wordlist_queue.empty() or self.need_to_stop:
                return
            for n in range(1, 5):
                thread_to_restart = getattr(self, 'thread' + str(n), None)
                if thread_to_restart != None and thread_to_restart.isFinished():
                    thread_to_restart.start()
        if evt == 'need_to_stop':
            self.need_to_stop = True
            tooltip('Stopping after an error', parent=mw)
        if evt == 'error':
            if self.need_to_stop:
                return  # report only the first error
            self.need_to_stop = True
            showText(("Fetching failed:\n%s") % self._rewriteError(args[0]))

        if evt == 'message':
            tooltip(
                (str(args[0])),
                parent=mw,
            )

    def on_add_word(self, word_entry):
        add_word(word_entry)
        self.fetched += 1
        tooltip(
            (str(self.fetched) + ' / ' + str(self.word_to_fetch)),
            parent=mw,
        )

    def _rewriteError(self, err):
        if "HTTP Error 401" in err or "HTTP Error 403" in err or "Not signed in" in err:
            return ("Authentication failed. Either your cookie expired (sign in again in the add-on settings) "
                    "or you are trying to delete entries from a community wordlist.\n\n" + err)
        if "HTTP Error 404" in err:
            return "Wordlist or word not found. Check the wordlist IDs in the add-on settings.\n\n" + err
        if "HTTP Error 5" in err:
            return ("Cambridge Dictionary refused the request. Try again in a few minutes; if it keeps happening, "
                    "your sign-in may have expired, so sign in again in the add-on settings.\n\n" + err)
        if "timed out" in err or "getaddrinfo" in err or "10060" in err or "10061" in err:
            return ("Couldn't connect to Cambridge Dictionary. Check your network connection, "
                    "or antivirus/firewall software blocking Anki.\n\n" + err)
        if "certificate verify failed" in err or "EOF occurred in violation of protocol" in err:
            return ("Error establishing a secure connection. This is usually caused by antivirus, firewall "
                    "or VPN software.\n\n" + err)
        return err


class FetchThread(QThread):
    _event = pyqtSignal(str, str)
    _add_word_event = pyqtSignal(object)

    def __init__(self, max_words=5, fetch_wordlist=False, wordlist_queue=None):
        QThread.__init__(self)
        self.config = get_config()
        self.downloader = CDDownloader(self.config['cookie'])
        self.max_words = max_words
        self.fetch_wordlist = fetch_wordlist
        self.wordlist_queue = wordlist_queue

    def run(self):
        if self.wordlist_queue == None:
            return
        try:
            if self.fetch_wordlist:
                self._fetch_wordlist()
                self.fireEvent('spawn_other_threads', str(self.wordlist_queue.qsize()))
                return
        except:
            err = traceback.format_exc()
            self.fireEvent("error", err)
            return

        try:
            self._fetch_words()
            self.fireEvent('batch_completed')
        except:
            err = traceback.format_exc()
            self.fireEvent("error", err)
            return

    def fireEvent(self, evt, args=''):
        #
        self._event.emit(evt, args)

    def addWordEvent(self, wd_entry):

        self._add_word_event.emit(wd_entry)

    def _fetch_wordlist(self):
        self.fireEvent('message', 'Starting fetching wordlists')
        self.downloader.clean_up()
        for wordlist_id in self.config['wordlist_ids']:
            self.downloader.fetch_wordlist_entries(wordlist_id)

        for wl_entry in self.downloader.wordlist:
            self.wordlist_queue.put(wl_entry)

    def _fetch_words(self):
        n = 0
        while n < self.max_words and not self.wordlist_queue.empty():
            wl_entry = self.wordlist_queue.get()
            self.downloader.clean_up()
            self.downloader.user_url = wl_entry.word_url
            self.downloader.get_word_defs()
            if self.downloader.word_data:
                wd_entry = self.downloader.find_word_by_wl_entry(wl_entry)
                if wd_entry != None:
                    self.addWordEvent(wd_entry)
                    self.downloader.delete_word_from_wordlist(wl_entry)
            n += 1


class WebPageView(QDialog):
    def __init__(self, user_url='', parent=None):
        self.user_url = user_url
        QDialog.__init__(self, parent or mw)
        self.setWindowTitle('Sign in to Cambridge Dictionary')
        self.resize(900, 700)
        self.webview = QWebEngineView()
        self.profile = QWebEngineProfile("storage", self.webview)
        self.cookie_store = self.profile.cookieStore()
        self.cookie_store.cookieAdded.connect(self.onCookieAdded)
        self.webpage = QWebEnginePage(self.profile, self.webview)
        self.webview.setPage(self.webpage)
        self.webview.urlChanged.connect(self.onUrlChanged)
        self.cookies = []
        self.initUI()

    def initUI(self):
        layout = QVBoxLayout()
        self.setLayout(layout)

        layout.addWidget(self.webview)
        self.webview.load(QUrl(self.user_url))
        self.webview.show()

    def onCookieAdded(self, cookie):
        # Keep the latest value of each cookie
        self.cookies = [c for c in self.cookies if not c.hasSameIdentifier(cookie)]
        self.cookies.append(QNetworkCookie(cookie))

    def get_cookie(self):
        cookie_builder = ""
        for c in self.cookies:
            # Get cookies that domain contains cambridge.org
            if "cambridge.org" not in str(c.domain()):
                continue

            name = bytearray(c.name()).decode()
            value = bytearray(c.value()).decode()
            cookie_builder = name + "=" + value + "; " + cookie_builder
        return cookie_builder

    def onUrlChanged(self, url):
        # Done once we're back on a dictionary page outside the sign-in flow
        # (third-party sign-in providers live on other hosts).
        if url.host() == 'dictionary.cambridge.org' and not url.path().startswith('/auth/'):
            self.accept()

