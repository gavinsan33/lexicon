# Lexicon

A fast, fully offline **French → English** dictionary for GNOME / Fedora (GTK4 + libadwaita),
built from English Wiktionary.

- Alphabetical index sidebar that opens at your word, like a printed dictionary
- "Nearby in the dictionary" list under every entry (4 words before / after)
- Filter the whole dictionary by part of speech (nouns, verbs, adjectives, proper nouns, …): the index, search,
  prev/next, random word and the nearby list all respect it
- Instant search-as-you-type; accent-insensitive (`etre` → être); typo suggestions
- Conjugations and inflections resolve to their base word: `allait` → *aller*, `chevaux` → *cheval*
- IPA, gender/plural, usage tags, bilingual example sentences, synonyms, etymology
- Pronunciation audio from Wiktionary (regional recordings, e.g. France / Canada). This is the only
  online feature: a clip is downloaded on first play, cached in `~/.cache/lexicon/audio`, and then replays offline
- ~98k headwords and ~280k inflected forms; no network access needed for definitions

## Install (Fedora, no root)
    git clone https://github.com/gavinsan33/lexicon && cd lexicon
    ./install.sh        # downloads the Wiktionary extract once (~590 MB) and builds the database
    ./uninstall.sh

Then open **Lexicon** from the Activities overview, or run `lexicon`.
Needs `python3-gobject` and `libadwaita` (default on Fedora Workstation). Use the system
Python (`/usr/bin/python3`); Homebrew's Python has no GTK bindings.

Run from source: `/usr/bin/python3 tools/build_db.py && /usr/bin/python3 -m lexicon`

## Shortcuts
Type anywhere to search · ↑/↓ in search: prev/next word · Ctrl+F focus search ·
Alt+←/→ history · Ctrl+↑/↓ prev/next word · Ctrl+R random · Ctrl+Q quit

## License
Code: MIT. Dictionary data: CC BY-SA 4.0 from Wiktionary — see `NOTICE.md`.
