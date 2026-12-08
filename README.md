![Publish on ankiweb.net](https://github.com/am-silex/anki_cambridge/actions/workflows/main.yml/badge.svg)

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
- **Settings…** (also the *Config* button in Tools > Add-ons): sign in, target deck, UK/US pronunciation, wordlists.

#### Signing in

Wordlists need a Cambridge account. In Settings click **Sign in…**: the Cambridge sign-in page opens in your
default browser, so you can use saved passwords or Google sign-in. Once signed in, copy the `Cookie` request header
(the dialog shows the steps: F12 > Network > reload > first request > Request Headers > Cookie) and paste it into
the dialog. The add-on checks it before saving. The cookie is stored only in the add-on settings and is sent only to
dictionary.cambridge.org. **Use Anki's browser instead** signs in inside Anki without copying anything, but
password managers and Google sign-in may not work there.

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

### What's new in 0.2.0
 - Menu moved to Tools, renamed actions, icon
 - Lookups and imports run in the background with Anki's progress window; adding notes is undoable
 - New definition picker: guide words, examples, picture thumbnails, audio preview, duplicate marking, select all/none
 - Settings reorganised; choose the deck for new notes; paste wordlist links instead of IDs; sign out
 - Sign in through your default browser (saved passwords, Google sign-in)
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

To run from a checkout on Windows, link it into Anki's add-ons folder (disable the AnkiWeb version first) and restart Anki:

```powershell
New-Item -ItemType Junction -Path "$env:APPDATA\Anki2\addons21\anki_cambridge" -Target "C:\path\to\anki_cambridge"
```

`Cambridge.py` has no Anki imports, so the scraper can be tried in plain Python with `beautifulsoup4` installed.
