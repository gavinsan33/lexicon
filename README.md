# Lexicon

A fast, fully offline **French ⇄ English** dictionary for GNOME / Fedora (GTK4 + libadwaita),
built from English Wiktionary.

- **FR → EN and EN → FR** with a toggle in the sidebar (Ctrl+Tab); French translations link back into the French entries
- Alphabetical index sidebar that opens at your word, like a printed dictionary
- "Nearby in the dictionary" list under every entry (4 words before / after)
- Filter the whole dictionary by part of speech (nouns, verbs, adjectives, proper nouns, …): the index, search,
  prev/next, random word and the nearby list all respect it
- Instant search-as-you-type; accent-insensitive (`etre` → être); typo suggestions
- Conjugations and inflections resolve to their base word: `allait` → *aller*, `chevaux` → *cheval*
- IPA, gender/plural, usage tags, bilingual example sentences, synonyms, etymology
- Pronunciation audio from Wiktionary (regional recordings, e.g. France / Canada). This is the only
  online feature: a clip is downloaded on first play, cached in `~/.cache/lexicon/audio`, and then replays offline
- ~97k French headwords, ~280k inflected forms and ~84k English headwords; no network access needed for definitions

## Install (Fedora, no root)
    git clone https://github.com/gavinsan33/lexicon && cd lexicon
    ./install.sh        # downloads the Wiktionary extract once (~590 MB) and builds the database
    ./uninstall.sh

Then open **Lexicon** from the Activities overview, or run `lexicon`.
Needs `python3-gobject` and `libadwaita` (default on Fedora Workstation). Use the system
Python (`/usr/bin/python3`); Homebrew's Python has no GTK bindings.

Run from source: `/usr/bin/python3 tools/build_db.py && /usr/bin/python3 -m lexicon`

## About the English → French side
It is derived by reversing the English glosses of the French entries (no extra download), ranked so that
primary senses, well-recorded (common) words and non-slang words come first. It is a good quick lookup for
everyday words, but it is not a hand-written translation dictionary: long-tail words can be missing or noisy
(e.g. `beautiful` does not list *beau*), and irregular English forms (`went`, `mice`) are not recognised.

## Shortcuts
Type anywhere (incl. Backspace) to search · ↑/↓ in search: prev/next word · Ctrl+F focus search ·
Alt+←/→ history · Ctrl+↑/↓ prev/next word · Ctrl+R random · Ctrl+Tab swap direction · Ctrl+⌫ clear search · Ctrl+Q quit

## License
Code: MIT. Dictionary data: CC BY-SA 4.0 from Wiktionary — see `NOTICE.md`.
