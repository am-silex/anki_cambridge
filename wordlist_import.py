"""
Tools > Cambridge Dictionary > Import from My Wordlists.

1. Download the words of the ticked wordlists in the background (Esc stops
   early; a word that fails is skipped and stays in its wordlist).
2. Review table: tick which words to import and which to keep in the
   wordlist (by default new words are imported and removed from the list).
3. Add the notes (undoable), remove the words from the wordlists, summary.
"""

import threading

from aqt import mw
from aqt.operations import QueryOp
from aqt.qt import (QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel, QPushButton, Qt,
                    QTableWidget, QTableWidgetItem, QVBoxLayout)
from aqt.utils import restoreGeom, saveGeom, showInfo, showWarning

from .Cambridge import CambridgeError, CDDownloader, download_wordlist_words
from .ui_common import ADDON_TITLE, explain_wordlist_error, setup_dialog, show_error
from .utils import add_notes, get_config, imported_index, plural, selected_wordlist_ids
from .wordlist_plan import ALREADY, NEW, UNMATCHED, build_rows, plan_import


def import_wordlists(parent=None):
    parent = parent or mw
    config = get_config()
    wordlist_ids = selected_wordlist_ids(config)
    if not config['cookie'] or not wordlist_ids:
        from .gui import open_settings
        showInfo('To import your wordlists, sign in and tick the lists to import in the add-on settings first.',
                 parent=parent, title=ADDON_TITLE)
        open_settings(parent)
        return
    # Updated by the download with the routing to the session's server (see ensure_session)
    session = {'cookie': config['cookie']}
    list_names = {w['id']: w['name'] for w in config['wordlists']}
    stop = threading.Event()

    def report(done, total):
        def update():
            if mw.progress.want_cancel():
                stop.set()
            label = ('Stopping after the current words…' if stop.is_set() else
                     'Downloading words: {} of {}\n(press Esc to stop and keep what was downloaded)'.format(
                         done, total))
            mw.progress.update(label=label, value=done, max=total)
        mw.taskman.run_on_main(update)

    def fetch(_col):
        downloader = CDDownloader(session['cookie'])
        for wordlist_id in wordlist_ids:
            downloader.fetch_wordlist_entries(wordlist_id)
        session['cookie'] = downloader.cookie
        return download_wordlist_words(downloader.wordlist, session['cookie'], stop=stop, on_progress=report)

    def fetched(result):
        rows = build_rows(result, imported_index(mw.col), list_names)
        summary = {'result': result, 'deck': config['deck'], 'added': 0, 'removed': 0, 'not_removed': [],
                   'kept': 0, 'skipped': 0}
        if not any(row.status != UNMATCHED for row in rows):
            _show_summary(parent, summary)
            return
        review = WordlistReviewDialog(rows, result, parent)
        if review.exec() != QDialog.DialogCode.Accepted:
            return
        plan = plan_import(rows)
        summary.update(added=len(plan.to_add), kept=len(plan.kept), skipped=len(plan.skipped))

        def remove_then_report(*_args):
            if plan.to_remove:
                _remove_from_wordlists(parent, session['cookie'], plan.to_remove, summary)
            else:
                _show_summary(parent, summary)

        if plan.to_add:
            add_notes(parent, plan.to_add, on_done=remove_then_report)
        else:
            remove_then_report()

    QueryOp(parent=parent, op=fetch, success=fetched) \
        .failure(lambda e: show_error(parent, explain_wordlist_error(e))) \
        .without_collection() \
        .with_progress('Reading your Cambridge wordlists…') \
        .run_in_background()


# ======================================================================
# Review table
# ======================================================================

COL_IMPORT, COL_WORD, COL_DEFINITION, COL_LIST, COL_KEEP = range(5)
STATUS_TEXT = {ALREADY: 'already in Anki', UNMATCHED: 'no single matching definition, stays in the wordlist'}


class WordlistReviewDialog(QDialog):
    GEOMETRY_KEY = 'cambridge_wordlist_review'

    def __init__(self, rows, result, parent=None):
        super().__init__(parent or mw)
        self.rows = rows
        self._loading = True
        setup_dialog(self, 'Import from your wordlists – ' + ADDON_TITLE)
        layout = QVBoxLayout(self)

        counts = {status: sum(r.status == status for r in rows) for status in (NEW, ALREADY, UNMATCHED)}
        intro = '<b>{}</b> to import.'.format(plural(counts[NEW], 'new word'))
        if counts[ALREADY]:
            intro += ' {} already in Anki.'.format(plural(counts[ALREADY], 'word'))
        if result.failed or result.cancelled:
            intro += ' {} not downloaded (they stay in your wordlists).'.format(
                plural(len(result.failed) + len(result.not_started), 'word'))
        intro_label = QLabel(intro + '<br>Imported words are removed from the wordlist unless you tick '
                                     '<i>Keep in wordlist</i>. Unticked new words stay in the wordlist for later.')
        intro_label.setWordWrap(True)
        layout.addWidget(intro_label)

        tools = QHBoxLayout()
        for text, state in (('Import all', True), ('Import none', False)):
            button = QPushButton(text)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, s=state: self._set_all(COL_IMPORT, s))
            tools.addWidget(button)
        tools.addSpacing(16)
        for text, state in (('Keep all', True), ('Keep none', False)):
            button = QPushButton(text)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, s=state: self._set_all(COL_KEEP, s))
            tools.addWidget(button)
        tools.addStretch()
        self.show_already = QCheckBox('Show words already in Anki ({})'.format(counts[ALREADY]))
        self.show_already.setEnabled(bool(counts[ALREADY]))
        self.show_already.toggled.connect(self._apply_filter)
        tools.addWidget(self.show_already)
        layout.addLayout(tools)

        self.table = QTableWidget(len(rows), 5)
        self.table.setHorizontalHeaderLabels(['Import', 'Word', 'Definition', 'Wordlist', 'Keep in wordlist'])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setWordWrap(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(COL_DEFINITION, QHeaderView.ResizeMode.Stretch)
        for column in (COL_IMPORT, COL_WORD, COL_LIST, COL_KEEP):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        for index, row in enumerate(rows):
            self._fill_row(index, row)
        self.table.itemChanged.connect(self._item_changed)
        layout.addWidget(self.table)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._loading = False
        self._apply_filter()
        self._refresh()
        self.resize(980, 620)
        restoreGeom(self, self.GEOMETRY_KEY)

    def _check_item(self, checked, enabled):
        item = QTableWidgetItem()
        flags = Qt.ItemFlag.ItemIsUserCheckable
        if enabled:
            flags |= Qt.ItemFlag.ItemIsEnabled
        item.setFlags(flags)
        item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        return item

    def _text_item(self, text, tooltip='', muted=False):
        item = QTableWidgetItem(text)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        if tooltip:
            item.setToolTip(tooltip)
        if muted:
            item.setForeground(self.palette().placeholderText())
        return item

    def _fill_row(self, index, row):
        word = row.word
        wl = row.wl_entry
        self.table.setItem(index, COL_IMPORT, self._check_item(row.import_, row.can_import))
        title = word.word_title if word else (wl.headword or wl.word_url.rstrip('/').split('/')[-1])
        pos = word.word_part_of_speech if word else ''
        self.table.setItem(index, COL_WORD, self._text_item(title + ('  ' + pos if pos else ''), wl.word_url))
        if word:
            definition = word.word_specific
            if row.status == ALREADY:
                definition += '  ({})'.format(STATUS_TEXT[ALREADY])
            tooltip = '\n'.join(word.word_examples[:3])
            self.table.setItem(index, COL_DEFINITION,
                               self._text_item(definition, tooltip, muted=row.status == ALREADY))
        else:
            self.table.setItem(index, COL_DEFINITION, self._text_item(
                (wl.definition + '  ' if wl.definition else '') + '(' + STATUS_TEXT[UNMATCHED] + ')', muted=True))
        self.table.setItem(index, COL_LIST, self._text_item(row.list_name))
        self.table.setItem(index, COL_KEEP, self._check_item(row.keep, row.can_keep))

    def _apply_filter(self, *_args):
        show_already = self.show_already.isChecked()
        for index, row in enumerate(self.rows):
            self.table.setRowHidden(index, row.status == ALREADY and not show_already)
        self.table.resizeRowsToContents()

    def _set_all(self, column, state):
        self._loading = True
        for index, row in enumerate(self.rows):
            if self.table.isRowHidden(index):
                continue
            item = self.table.item(index, column)
            if item.flags() & Qt.ItemFlag.ItemIsEnabled:
                item.setCheckState(Qt.CheckState.Checked if state else Qt.CheckState.Unchecked)
        self._loading = False
        self._read_back()
        self._refresh()

    def _item_changed(self, item):
        if self._loading or item.column() not in (COL_IMPORT, COL_KEEP):
            return
        self._read_back()
        self._refresh()

    def _read_back(self):
        for index, row in enumerate(self.rows):
            if row.can_import:
                row.import_ = self.table.item(index, COL_IMPORT).checkState() == Qt.CheckState.Checked
            if row.status != UNMATCHED:
                row.keep = self.table.item(index, COL_KEEP).checkState() == Qt.CheckState.Checked

    def _refresh(self):
        # Keep is only available for words that are (or will be) in Anki
        self._loading = True
        for index, row in enumerate(self.rows):
            if row.status == NEW:
                keep_item = self.table.item(index, COL_KEEP)
                flags = Qt.ItemFlag.ItemIsUserCheckable
                if row.can_keep:
                    flags |= Qt.ItemFlag.ItemIsEnabled
                keep_item.setFlags(flags)
        self._loading = False
        plan = plan_import(self.rows)
        if plan.to_add:
            text = 'Import {}'.format(plural(len(plan.to_add), 'word'))
        elif plan.to_remove:
            text = 'Remove {} from wordlists'.format(plural(len(plan.to_remove), 'word'))
        else:
            text = 'Nothing to do'
        self.ok_button.setText(text)
        self.ok_button.setEnabled(bool(plan.to_add or plan.to_remove))

    def done(self, result):
        saveGeom(self, self.GEOMETRY_KEY)
        super().done(result)


# ======================================================================
# Remove from wordlists, summary
# ======================================================================

def _remove_from_wordlists(parent, cookie, wl_entries, summary):
    def op(_col):
        downloader = CDDownloader(cookie)
        removed, not_removed = 0, []
        for done, wl_entry in enumerate(wl_entries, start=1):
            try:
                downloader.delete_word_from_wordlist(wl_entry)
                removed += 1
            except CambridgeError as e:
                not_removed.append((wl_entry, e))
            mw.taskman.run_on_main(lambda d=done: mw.progress.update(
                label='Removing imported words from your wordlists: {} of {}'.format(d, len(wl_entries)),
                value=d, max=len(wl_entries)))
        return removed, not_removed

    def success(outcome):
        summary['removed'], summary['not_removed'] = outcome
        _show_summary(parent, summary)

    QueryOp(parent=parent, op=op, success=success) \
        .failure(lambda e: show_error(parent, 'The words were imported, but removing them from your wordlists '
                                              'failed:\n\n' + explain_wordlist_error(e))) \
        .without_collection() \
        .with_progress('Removing imported words from your wordlists…') \
        .run_in_background()


def _headwords(wl_entries, limit=10):
    names = [wl.headword or wl.word_url.rstrip('/').split('/')[-1] for wl in wl_entries]
    text = ', '.join(names[:limit])
    return text + (', …' if len(names) > limit else '')


def _show_summary(parent, summary):
    result = summary['result']
    lines = []
    if summary['added']:
        lines.append('Added {} to “{}”.'.format(plural(summary['added'], 'word'), summary['deck']))
    if summary['removed']:
        lines.append('Removed {} from your wordlists.'.format(plural(summary['removed'], 'word')))
    if summary['kept']:
        lines.append('{} in Anki kept in your wordlists.'.format(plural(summary['kept'], 'word')))
    if summary['skipped']:
        lines.append('{} left in your wordlists for later.'.format(plural(summary['skipped'], 'new word')))
    if summary['not_removed']:
        entries = [wl for wl, _e in summary['not_removed']]
        lines.append('{} could not be removed from your wordlists: {}. They are in Anki; to remove them later, '
                     'tick “Show words already in Anki” in the next import and untick “Keep in wordlist”.'.format(
                         plural(len(entries), 'word'), _headwords(entries)))
    if result.cancelled:
        lines.append('Stopped early: {} not downloaded and still in your wordlists.'.format(
            plural(len(result.not_started), 'word')))
    if result.failed:
        entries = [wl for wl, _e in result.failed]
        lines.append('{} could not be downloaded and stayed in your wordlists: {}.\nReason: {}'.format(
            plural(len(entries), 'word'), _headwords(entries), explain_wordlist_error(result.failed[0][1])))
    if result.unmatched:
        lines.append('{} could not be matched to a single dictionary definition and stayed in your '
                     'wordlists: {}.'.format(plural(len(result.unmatched), 'word'), _headwords(result.unmatched)))
    if not lines:
        lines.append('Your wordlists are empty: there was nothing to import.')

    if not (summary['added'] or summary['removed']) and result.failed:
        showWarning('\n\n'.join(lines), parent=parent, title=ADDON_TITLE)
    else:
        showInfo('\n\n'.join(lines), parent=parent, title=ADDON_TITLE)
