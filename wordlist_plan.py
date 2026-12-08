"""
Decisions for importing words from Cambridge wordlists (no Anki imports, so
it can be tested on its own).

A wordlist is a queue: imported words are removed from it, unless the user
ticks "Keep in wordlist" in the review table. What was imported before is
tracked by the Cambridge sense ID stored in each note's CambridgeID field
(notes made by older versions, without an ID, are matched by word and
definition), so kept words are recognised on later imports and on other
computers.
"""

NEW = 'new'              # not in the collection yet
ALREADY = 'already'      # a note with this Cambridge ID (or word and definition) exists
UNMATCHED = 'unmatched'  # no single matching definition: left alone in the wordlist


class ImportedIndex():
    """What's already in the collection: Cambridge IDs, plus (word, definition) for old notes."""

    def __init__(self, sense_ids=(), pairs=()):
        self.sense_ids = set(sense_ids)
        self.pairs = set(pairs)

    def __contains__(self, word):
        if word.senseId and word.senseId in self.sense_ids:
            return True
        return (word.word_title, word.word_specific) in self.pairs


class ReviewRow():
    def __init__(self, wl_entry, word, status, list_name):
        self.wl_entry = wl_entry
        self.word = word
        self.status = status
        self.list_name = list_name
        # Defaults: import new words and take them out of the wordlist; words
        # already in Anki were kept on purpose earlier, so they stay.
        self.import_ = status == NEW
        self.keep = status != NEW

    @property
    def can_import(self):
        return self.status == NEW

    @property
    def can_keep(self):
        # Keep only matters for words that are (or will be) in the collection
        return self.status == ALREADY or (self.status == NEW and self.import_)


def build_rows(result, imported, list_names):
    """Rows for the review table from a WordlistDownload result.

    imported: ImportedIndex of the collection; list_names: wordlist id (str) -> name
    """
    def list_name(wl_entry):
        return list_names.get(str(wl_entry.wordlist_id), str(wl_entry.wordlist_id))

    rows = []
    for wl_entry, word in result.found:
        rows.append(ReviewRow(wl_entry, word, ALREADY if word in imported else NEW, list_name(wl_entry)))
    for wl_entry in result.unmatched:
        rows.append(ReviewRow(wl_entry, None, UNMATCHED, list_name(wl_entry)))
    return rows


class ImportPlan():
    def __init__(self):
        self.to_add = []       # word entries to add as notes
        self.to_remove = []    # wordlist entries to delete from Cambridge
        self.kept = []         # wordlist entries in Anki that stay in the wordlist
        self.skipped = []      # new words left for later (stay in the wordlist)


def plan_import(rows):
    plan = ImportPlan()
    for row in rows:
        if row.status == UNMATCHED:
            continue
        if row.status == NEW and not row.import_:
            plan.skipped.append(row.wl_entry)
            continue
        if row.status == NEW:
            plan.to_add.append(row.word)
        (plan.kept if row.keep else plan.to_remove).append(row.wl_entry)
    return plan
