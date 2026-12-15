"""Import from My Wordlists: which words are new, which get imported, removed from the list or kept."""
import cambridge_addon.Cambridge as C
from cambridge_addon.wordlist_plan import ALREADY, NEW, UNMATCHED, ImportedIndex, build_rows, plan_import


def wl(i, list_id=10):
    e = C.wordlist_entry()
    e.wordlist_id, e.word_id, e.senseId, e.headword = list_id, 1000 + i, 'ID_%d' % i, 'w%d' % i
    return e


def word(i):
    w = C.word_entry()
    w.senseId, w.word_title, w.word_specific = 'ID_%d' % i, 'w%d' % i, 'def %d' % i
    return w


def ids(entries):
    return sorted(e.word_id for e in entries)


def test_imported_index_by_sense_id_or_word_and_definition():
    index = ImportedIndex({'ID_1'}, {('w2', 'def 2')})
    assert word(1) in index and word(2) in index and word(3) not in index
    no_id = word(4)
    no_id.senseId = ''
    assert no_id not in index


def rows():
    result = C.WordlistDownload()
    result.found = [(wl(i), word(i)) for i in range(1, 6)]  # 1 and 2 already in Anki; 3, 4, 5 new
    result.unmatched = [wl(9)]
    built = build_rows(result, ImportedIndex({'ID_1'}, {('w2', 'def 2')}), {'10': 'Phrasal verbs'})
    return built, {row.wl_entry.word_id: row for row in built}


def test_rows_and_defaults():
    built, by_id = rows()
    assert [by_id[1000 + i].status for i in (1, 2, 3, 4, 5, 9)] == [ALREADY, ALREADY, NEW, NEW, NEW, UNMATCHED]
    assert by_id[1003].list_name == 'Phrasal verbs'
    # new: import and remove from the list; already imported: left alone; unmatched: untouched
    plan = plan_import(built)
    assert [w.senseId for w in plan.to_add] == ['ID_3', 'ID_4', 'ID_5']
    assert ids(plan.to_remove) == [1003, 1004, 1005] and ids(plan.kept) == [1001, 1002] and plan.skipped == []
    assert by_id[1003].can_keep and by_id[1001].can_keep
    assert not by_id[1009].can_keep and not by_id[1001].can_import


def test_user_choices():
    built, by_id = rows()
    by_id[1004].import_ = False   # skip w4
    by_id[1005].keep = True       # keep w5 in the list after importing
    by_id[1001].keep = False      # clean up already-imported w1
    assert not by_id[1004].can_keep
    plan = plan_import(built)
    assert [w.senseId for w in plan.to_add] == ['ID_3', 'ID_5']
    assert ids(plan.to_remove) == [1001, 1003] and ids(plan.kept) == [1002, 1005] and ids(plan.skipped) == [1004]


def test_clean_cookie():
    cc = C.clean_cookie
    assert cc('a=1; b=2') == 'a=1; b=2'
    assert cc('Cookie: a=1;b=2 ') == 'a=1; b=2'
    assert cc('cookie: a=1; b=2') == 'a=1; b=2'
    assert cc('GET / HTTP/1.1\nHost: dictionary.cambridge.org\nCookie: s=xyz==; t=1\n'
              'Accept: text/html;q=0.9') == 's=xyz==; t=1'
    assert cc('  a=1;\n b=2\n') == 'a=1; b=2'
    assert cc('') == '' and cc('hello') == ''
