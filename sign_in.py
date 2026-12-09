"""
Signing in to Cambridge Dictionary in a browser window inside Anki.

The window collects the Cambridge cookies itself and closes once the user is
back on a dictionary page. Its profile is kept on disk, so the next sign-in
usually needs no password. (A cookie can also be pasted by hand under
Settings > Advanced.)
"""

from aqt import mw
from aqt.qt import QDialog, QUrl, QVBoxLayout, QWebEnginePage, QWebEngineProfile, QWebEngineView

# aqt.qt doesn't re-export QNetworkCookie
from PyQt6.QtNetwork import QNetworkCookie

from .Cambridge import clean_cookie
from ._names import AUTH_URL, USER_AGENT
from .ui_common import ADDON_TITLE, setup_dialog


def sign_in(parent):
    """Ask the user to sign in. Returns the cookie, or '' if cancelled."""
    dialog = BuiltinSignInDialog(AUTH_URL, parent)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return clean_cookie(dialog.get_cookie())
    return ''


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
