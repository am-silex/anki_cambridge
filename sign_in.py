"""
Signing in to Cambridge Dictionary.

Default: sign in in your own browser (saved passwords, Google login), then
paste the cookie into the add-on. The add-on can't read the browser's login
itself: browsers encrypt their cookie stores and hide login cookies from
pages. The cookie is checked against Cambridge before it is saved.

Alternative: the built-in browser window, which collects the cookie by itself.
"""

from aqt import mw
from aqt.operations import QueryOp
from aqt.qt import (QApplication, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QUrl,
                    QVBoxLayout, QWebEnginePage, QWebEngineProfile, QWebEngineView)
from aqt.utils import openLink

# aqt.qt doesn't re-export QNetworkCookie
from PyQt6.QtNetwork import QNetworkCookie

from .Cambridge import CDDownloader, clean_cookie
from ._names import AUTH_URL, USER_AGENT
from .ui_common import ADDON_TITLE, MUTED, explain_wordlist_error, setup_dialog

STEPS_HTML = '''
<ol style="margin-left: -20px;">
<li>Sign in on the Cambridge Dictionary page that opened in your browser
    (<a href="{auth}">open it again</a>).</li>
<li>On any Cambridge Dictionary page press <b>F12</b>, open the <b>Network</b> tab and reload the page (<b>F5</b>).</li>
<li>Click the first request in the list. Under <b>Request Headers</b>, find <b>Cookie</b>,
    select its whole value and copy it.<br>
    <span style="{muted}">Firefox: right-click the request › Copy Value › Copy Request Headers also works.</span></li>
<li>Paste it below.</li>
</ol>
'''


def sign_in(parent):
    """Ask the user to sign in. Returns the cookie, or '' if cancelled."""
    dialog = BrowserSignInDialog(parent)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return dialog.cookie
    if dialog.use_builtin:
        builtin = BuiltinSignInDialog(AUTH_URL, parent)
        if builtin.exec() == QDialog.DialogCode.Accepted:
            return clean_cookie(builtin.get_cookie())
    return ''


def _looks_like_cookie(text):
    text = clean_cookie(text)
    return '=' in text and len(text) > 20 and ' ' not in text.replace('; ', ';')


class BrowserSignInDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent or mw)
        setup_dialog(self, 'Sign in to Cambridge Dictionary')
        self.setMinimumWidth(560)
        self.cookie = ''
        self.use_builtin = False
        layout = QVBoxLayout(self)

        intro = QLabel('Your browser is opening the Cambridge Dictionary sign-in page, so you can use your saved '
                       'password or Google. Then hand your sign-in to Anki:')
        intro.setWordWrap(True)
        layout.addWidget(intro)
        steps = QLabel(STEPS_HTML.format(auth=AUTH_URL, muted=MUTED))
        steps.setWordWrap(True)
        steps.linkActivated.connect(openLink)
        layout.addWidget(steps)

        paste_row = QHBoxLayout()
        self.edit = QLineEdit()
        self.edit.setPlaceholderText('Paste the Cookie value here')
        self.edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.edit.setClearButtonEnabled(True)
        paste_row.addWidget(self.edit, 1)
        paste_button = QPushButton('Paste')
        paste_button.setAutoDefault(False)
        paste_button.clicked.connect(lambda: self.edit.setText(QApplication.clipboard().text()))
        paste_row.addWidget(paste_button)
        layout.addLayout(paste_row)

        self.status = QLabel('The cookie is only stored in your Anki add-on settings and sent to '
                             'dictionary.cambridge.org.')
        self.status.setStyleSheet(MUTED)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_button.setText('Sign in')
        builtin = buttons.addButton('Use Anki’s browser instead', QDialogButtonBox.ButtonRole.ResetRole)
        builtin.clicked.connect(self._use_builtin)
        buttons.accepted.connect(self._check)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.edit.textChanged.connect(lambda text: self.ok_button.setEnabled(bool(clean_cookie(text))))
        self.ok_button.setEnabled(False)
        clipboard = QApplication.clipboard().text()
        if _looks_like_cookie(clipboard):
            self.edit.setText(clipboard)
            self.status.setText('Found a cookie in your clipboard. Click Sign in to check it.')
        openLink(AUTH_URL)

    def _use_builtin(self):
        self.use_builtin = True
        self.reject()

    def _check(self):
        cookie = clean_cookie(self.edit.text())
        self.ok_button.setEnabled(False)
        self.status.setStyleSheet('')
        self.status.setText('Checking your sign-in with Cambridge Dictionary…')

        def success(wordlists):
            self.cookie = cookie
            self.accept()

        def failure(error):
            self.ok_button.setEnabled(True)
            self.status.setStyleSheet('color: #c0392b;')
            self.status.setText('That cookie didn’t work: ' + explain_wordlist_error(error).split('\n')[0] +
                                ' Make sure you copied the whole Cookie value after signing in.')

        QueryOp(parent=self, op=lambda _col: CDDownloader(cookie).fetch_my_wordlists(),
                success=success).failure(failure).without_collection().run_in_background()


class BuiltinSignInDialog(QDialog):
    """Built-in browser window for signing in; collects the Cambridge cookies itself."""

    def __init__(self, user_url, parent=None):
        super().__init__(parent or mw)
        setup_dialog(self, 'Sign in to Cambridge Dictionary – ' + ADDON_TITLE)
        self.resize(900, 720)
        self.cookies = []
        self.webview = QWebEngineView()
        self.profile = QWebEngineProfile("storage", self.webview)
        # Present as a regular Chrome browser: some sign-in providers (e.g. Google) refuse embedded browsers
        self.profile.setHttpUserAgent(USER_AGENT)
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
