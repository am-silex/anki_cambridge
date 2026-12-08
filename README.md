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
- **Import from My Wordlists**: adds the words saved in your Cambridge wordlists, then removes them from the lists.
- **Settings…** (also the *Config* button in Tools > Add-ons): sign in, target deck, UK/US pronunciation, wordlists.

To import wordlists, open Settings, click **Sign in…**, log in with your Cambridge account (the window closes by itself),
then paste your wordlist links.

### What's new in 0.2.0
 - Menu moved to Tools, renamed actions, icon
 - Lookups and imports run in the background with Anki's progress window; adding notes is undoable
 - New definition picker: guide words, examples, picture thumbnails, audio preview, duplicate marking, select all/none
 - Settings reorganised; choose the deck for new notes; paste wordlist links instead of IDs; sign out
 - Wordlist words are removed from Cambridge only after their notes were added

### What's new in 0.1.0
 - Updated to the current Anki API (works with Anki 23.x-26.x)
 - Settings are stored by Anki, so they survive add-on updates
 - Pictures are downloaded again; US audio is the real US recording; every definition keeps its meaning

### Development

Official Anki Add-on writing [reference](https://addon-docs.ankiweb.net/intro.html)

To run from a checkout on Windows, link it into Anki's add-ons folder (disable the AnkiWeb version first) and restart Anki:

```powershell
New-Item -ItemType Junction -Path "$env:APPDATA\Anki2ddons21nki_cambridge" -Target "C:\path	onki_cambridge"
```

`Cambridge.py` has no Anki imports, so the scraper can be tried in plain Python with `beautifulsoup4` installed.
