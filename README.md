[![Check](https://github.com/am-silex/anki_cambridge/actions/workflows/ci.yml/badge.svg)](https://github.com/am-silex/anki_cambridge/actions/workflows/ci.yml)
[![Release](https://github.com/am-silex/anki_cambridge/actions/workflows/release.yml/badge.svg)](https://github.com/am-silex/anki_cambridge/actions/workflows/release.yml)

Anki Add-on for integration with Cambridge Dictionary website - https://dictionary.cambridge.org/

IMPORTANT: This add-on doesn't use official API - only web-scraping.

Requires Anki 2.1.50 or newer (tested against the Anki 26.9 API).

### Usage

Everything is under **Tools > Cambridge Dictionary**:

- **Add Word…** (Ctrl+L): type a word or phrase, or paste a Cambridge Dictionary link. Pick the definitions you want
  (with guide words, examples, pictures and UK/US audio preview); definitions already in your collection are marked.
  Each definition becomes a note with word, definition, grammar, IPA, audio, picture and examples.
  Adding can be undone with Edit > Undo.
- **Import from My Wordlists**: downloads the words in your ticked Cambridge wordlists and lets you review them
  before anything is added (see below). Imports run only when you choose this command.
- **Settings…** (also the *Config* button in Tools > Add-ons): sign in, target deck, UK/US pronunciation,
  dictionaries, wordlists. Add Word uses Cambridge's English dictionaries; tick **Choose dictionaries** to pick from
  all Cambridge dictionaries instead (Learner's, Essential British/American, bilingual ones such as English–Russian,
  whose translations go into the definition).
  Settings has three tabs: *General*, *Wordlists* and *Pictures & audio*.
  **Download missing pictures and audio** (on the *Pictures & audio* tab) looks up the words of your notes without a
  picture or audio on Cambridge and adds the picture of their own meaning and the UK/US audio ticked in Settings,
  where there are any. It also stores pictures that notes from old versions of the add-on only linked to. It shows its progress, can be stopped with Esc (what was found is kept),
  ends with a summary and can be undone with Edit > Undo. Words it has checked are remembered and skipped next
  time, so a stopped run carries on where it left off; tick *Check words again* to include them.

#### Signing in

Wordlists need a Cambridge account. In Settings click **Sign in…** and sign in in the window that opens; it closes
by itself and your sign-in is saved right away. The window remembers you, so signing in again is usually quick.
Your browser's saved passwords aren't available there, and Google may refuse to sign in inside Anki; use your
Cambridge email and password in that case.

Anki can't take over a sign-in from your own browser: Cambridge has no "return to app" sign-in for other apps, and
browsers keep their logins to themselves. If you need to, you can paste a `Cookie` header copied from your browser
under Settings > Advanced. The cookie is stored only in the add-on settings and is sent only to
dictionary.cambridge.org.

After signing in, your wordlists appear in Settings, ticked. Untick the ones you don't want imported, or add other
lists (e.g. community wordlists) by link.

#### Importing wordlists

A wordlist works as a queue: imported words are removed from it. The import downloads every word (press Esc to stop
and keep what was already downloaded) and then shows a review table:

- **Import**: untick a word to skip it this time.
- **Keep in wordlist**: tick it to leave the word in your Cambridge wordlist after importing.
- Words already in Anki are hidden by default; **Show words already in Anki** lists them, so you can also remove
  them from the wordlist by unticking Keep.

Words that fail to download, or that the add-on can't match to a definition, stay in the wordlist.

Each note stores the Cambridge ID of its definition in the `CambridgeID` field. That is how the add-on knows what is
already in your collection (older notes without the ID are matched by word and definition). The first time the
field is added to an existing note type, Anki asks to confirm, because the next sync has to be a full sync.

### What's new in 0.2.3
 - Installs on Anki newer than 26.09.5 again (e.g. 26.11): AnkiWeb had the add-on capped at 26.09.5

### What's new in 0.2.2
 - Clearer AnkiWeb description: card types, sign-in, where to report problems

### What's new in 0.2.1
 - AnkiWeb lists the supported Anki versions up to the current release (26.09.5)

### What's new in 0.2.0
 - Choose the dictionaries Add Word uses, from all Cambridge dictionaries, bilingual ones included (issue #18)
 - Download missing pictures and audio: finds them on Cambridge for notes without them, and stores pictures old
   notes only linked to (existing pictures and audio are never replaced)
 - Menu moved to Tools, renamed actions, icon
 - Lookups and imports run in the background with Anki's progress window; adding notes is undoable
 - New definition picker: guide words, examples, picture thumbnails, audio preview, duplicate marking, select all/none
 - Settings reorganised; choose the deck for new notes; paste wordlist links instead of IDs; sign out
 - Sign-in is saved as soon as it succeeds
 - Your wordlists are found automatically after signing in (tick the ones to import, or tick all)
 - Import review table: choose which words to import and which to keep in the wordlist
 - Already imported words are tracked by their Cambridge ID (new `CambridgeID` field)
 - Import skips words that fail (they stay in the wordlist), can be stopped with Esc, and ends with a summary;
   words are removed from Cambridge only after their notes were added

### What's new in 0.1.0
 - Updated to the current Anki API (works with Anki 23.x-26.x)
 - Settings are stored by Anki, so they survive add-on updates
 - Pictures are downloaded again; US audio is the real US recording; every definition keeps its meaning

### Development

Official Anki Add-on writing [reference](https://addon-docs.ankiweb.net/intro.html)

Every push and pull request is checked (*Check* workflow): lint, tests, build, and a dry run of the AnkiWeb
upload. A release runs the tests too, before anything is published.

#### Tests

`python -m pytest tests` (needs `pytest` and `beautifulsoup4`). The tests need neither Anki nor the network:
`tests/stubs` has small stand-ins for the parts of `anki` and `aqt` the add-on uses, and every Cambridge or
AnkiWeb answer is faked in the test. They cover the page parser, wordlists (discovery, server routing, downloads,
import plan), *Download missing pictures and audio* and the AnkiWeb upload script; the dialogs need a real Anki.
Remembered words go to a temporary folder, never to the add-on's `user_files`.
`python .github/scripts/build_addon.py` builds `dist/cambridge-dictionary-<version>.ankiaddon` locally.

#### Releasing

1. Set `__version__` in `__init__.py` and add the changes to *What's new* above.
2. Commit, then tag and push: `git tag v0.2.0 && git push origin v0.2.0`.

The *Release* workflow then builds the add-on, creates the GitHub Release with the `.ankiaddon` attached, and
uploads it to [AnkiWeb](https://ankiweb.net/shared/info/1875288089). The AnkiWeb listing (title, tags, supported
Anki versions) is in `.github/ankiweb.json`, its description in `.github/ankiweb-description.md`. Supported versions
use Anki's point versions (2.1.50 = `50`, 26.09.5 = `260905`); the maximum is the newest Anki version tested, and newer ones get the file too
(AnkiWeb shows it as `26.09.5+`). A negative maximum would be a hard limit: no newer Anki could install it. A new minimum
adds a version range and closes the earlier one, so older Anki versions keep the file they had.

The upload signs in with the repository secrets `ANKILOGIN` and `ANKIPASSWORD` and runs in the `ankiweb`
environment (add required reviewers there to approve each upload). From the Actions tab, *Release* can also be run
for an existing tag, e.g. to retry the AnkiWeb upload. AnkiWeb has no official upload API: the workflow uses the
requests of AnkiWeb's own upload page, so a change to AnkiWeb can break it; the GitHub Release is created first, so
its file can always be uploaded by hand at https://ankiweb.net/shared/upload.

To run from a checkout on Windows, link it into Anki's add-ons folder (disable the AnkiWeb version first) and restart Anki:

```powershell
New-Item -ItemType Junction -Path "$env:APPDATA\Anki2\addons21\anki_cambridge" -Target "C:\path\to\anki_cambridge"
```

`Cambridge.py` has no Anki imports, so the scraper can be tried in plain Python with `beautifulsoup4` installed.
