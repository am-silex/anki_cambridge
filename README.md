![Publish on ankiweb.net](https://github.com/am-silex/anki_cambridge/actions/workflows/main.yml/badge.svg)

Anki Add-on for integration with Cambridge Dictionary website - https://dictionary.cambridge.org/

IMPORTANT: This add-on doesn't use official API - only web-scraping.

Requires Anki 2.1.50 or newer (tested against the Anki 26.9 API).

### What's new in 0.1.0
 - Updated to the current Anki API (works with Anki 23.x-26.x)
 - Settings are stored by Anki, so they survive add-on updates (also available via Tools > Add-ons > Config)
 - Pictures are downloaded again; US audio is the real US recording; every definition keeps its meaning
 - You can type a plain word instead of a link
 - Network errors are shown as messages instead of crashing

### Features
 - Upgraded to Qt6
 - Creating notes from link to a word (word title, definition, grammar, IPA, sound, meanings, examples)
 - Fetching words from your word lists (with auto-deletion)
 - Config settings management - save cookie, word list IDs
 - Native authentication - through Cambridge account

### Auth with native authentication

- Click on Sign in
- Write your Cambridge email and password
- Click on Log in 
- Once you are authenticated, you can close the web window
- The cookie will be stored automatically in the configuration

### Development

Official Anki Add-on writing [reference](https://addon-docs.ankiweb.net/intro.html)

To run from a checkout on Windows, link it into Anki's add-ons folder (disable the AnkiWeb version first) and restart Anki:

```powershell
New-Item -ItemType Junction -Path "$env:APPDATA\Anki2ddons21nki_cambridge" -Target "C:\path	onki_cambridge"
```

`Cambridge.py` has no Anki imports, so the scraper can be tried in plain Python with `beautifulsoup4` installed.
