"""Offline dictionary store: an alphabetical index held in memory plus a
read-only SQLite file for the definitions. Pure stdlib (no GTK)."""

from __future__ import annotations

import bisect
import difflib
import json
import sqlite3
import unicodedata
from dataclasses import dataclass, field


def normalize(text: str) -> str:
    """Sort/search key: lowercase, accents and punctuation/spaces removed."""
    text = unicodedata.normalize("NFKD", text.lower().replace("œ", "oe").replace("æ", "ae"))
    return "".join(c for c in text if c.isalnum())


def clean(text: str) -> str:
    return " ".join(text.lower().replace("’", "'").replace("-", " ").split())


COMMONS = "https://upload.wikimedia.org/wikipedia/commons/"


@dataclass
class Sense:
    pos: str
    num: int
    gloss: str
    tags: list[str] = field(default_factory=list)
    examples: list[list[str]] = field(default_factory=list)  # [french, english]
    synonyms: list[str] = field(default_factory=list)
    antonyms: list[str] = field(default_factory=list)
    head: str = ""   # e.g. "cheval m (plural chevaux)" — on the first sense of a part of speech
    ipa: str = ""
    audio: list[list[str]] = field(default_factory=list)  # [commons path, label]


@dataclass
class Entry:
    index: int
    word: str
    etymology: str
    senses: list[Sense]

    def audio(self) -> list[list[str]]:
        """Distinct recordings across all parts of speech: [url, label]."""
        out, seen = [], set()
        for s in self.senses:
            for path, label in s.audio:
                if path not in seen:
                    seen.add(path)
                    out.append([COMMONS + path, label])
        return out[:4]

    def groups(self) -> list[tuple[str, list[Sense]]]:
        out: list[tuple[str, list[Sense]]] = []
        for s in self.senses:
            if not out or out[-1][0] != s.pos:
                out.append((s.pos, []))
            out[-1][1].append(s)
        return out


class Dictionary:
    def __init__(self, path: str):
        self.con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
        rows = self.con.execute("SELECT word, key FROM entries ORDER BY id").fetchall()
        self.words: list[str] = [r[0] for r in rows]
        self.keys: list[str] = [r[1] for r in rows]
        self._lower: dict[str, int] = {}
        for i, w in enumerate(self.words):
            self._lower.setdefault(clean(w), i)
        self._forms: dict[str, tuple[int, str]] = {
            f: (i, n) for f, i, n in self.con.execute("SELECT form, entry_id, note FROM forms")}

    def __len__(self) -> int:
        return len(self.words)

    # ---- locating words -------------------------------------------------
    def prefix_index(self, query: str) -> int:
        """Position where `query` would be filed alphabetically (clamped)."""
        return min(bisect.bisect_left(self.keys, normalize(query)), len(self.keys) - 1)

    def has_prefix(self, query: str, i: int) -> bool:
        k = normalize(query)
        return bool(k) and self.keys[i].startswith(k)

    def exact(self, query: str) -> int | None:
        q = clean(query)
        if q in self._lower:
            return self._lower[q]
        k = normalize(query)
        i = bisect.bisect_left(self.keys, k)
        if k and i < len(self.keys) and self.keys[i] == k:
            return i  # accent-insensitive: "etre" -> être
        return None

    def lookup(self, query: str) -> tuple[int, str | None] | None:
        """Exact headword, else an inflected form ('allait' -> aller). Returns (index, note)."""
        hit = self.exact(query)
        if hit is not None:
            return hit, None
        f = self._forms.get(clean(query).replace(" ", "-")) or self._forms.get(clean(query))
        if f:
            return f[0], f"“{query.strip()}” — {f[1]}"
        return None

    def suggest(self, query: str, n: int = 8) -> list[int]:
        k = normalize(query)
        if not k:
            return []
        lo = bisect.bisect_left(self.keys, k[0])
        hi = bisect.bisect_left(self.keys, k[0] + "\uffff")
        keys = {self.keys[i]: i for i in range(hi - 1, lo - 1, -1) if abs(len(self.keys[i]) - len(k)) <= 3}
        close = difflib.get_close_matches(k, list(keys), n=n, cutoff=0.6)
        return [keys[c] for c in close]

    def letter_index(self, letter: str) -> int:
        return min(bisect.bisect_left(self.keys, letter.lower()), len(self.keys) - 1)

    # ---- content --------------------------------------------------------
    def entry(self, index: int) -> Entry:
        rows = self.con.execute(
            "SELECT pos, num, gloss, data FROM senses WHERE entry_id=? ORDER BY rowid", (index,)).fetchall()
        senses = []
        for pos, num, gloss, data in rows:
            d = json.loads(data)
            senses.append(Sense(pos, num, gloss, d.get("tags", []), d.get("ex", []), d.get("syn", []),
                                d.get("ant", []), d.get("head", ""), d.get("ipa", ""), d.get("audio", [])))
        etym = self.con.execute("SELECT etym FROM entries WHERE id=?", (index,)).fetchone()[0]
        return Entry(index, self.words[index], etym or "", senses)

    def previews(self, lo: int, hi: int) -> dict[int, tuple[str, str]]:
        """First definition for each entry in [lo, hi]."""
        rows = self.con.execute(
            "SELECT entry_id, pos, gloss, MIN(rowid) FROM senses "
            "WHERE entry_id BETWEEN ? AND ? GROUP BY entry_id", (lo, hi)).fetchall()
        return {r[0]: (r[1], r[2]) for r in rows}
