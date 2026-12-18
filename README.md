# Lexicon

A fast, fully offline **French → English** dictionary for GNOME / Fedora (GTK4 + libadwaita),
built from English Wiktionary.

- Alphabetical index sidebar that opens at your word, like a printed dictionary
- "Nearby in the dictionary" list under every entry (4 words before / after)
- Instant search-as-you-type; accent-insensitive (`etre` → être); typo suggestions
- Conjugations and inflections resolve to their base word: `allait` → *aller*, `chevaux` → *cheval*
- IPA, gender/plural, usage tags, bilingual example sentences, synonyms, etymology
- ~98k headwords and ~280k inflected forms; no network access at runtime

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
