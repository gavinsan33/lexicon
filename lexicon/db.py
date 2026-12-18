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
    gender: str = ""   # English -> French only: "m", "f", ...
    ctx: str = ""      # English -> French only: the French word's own definition, for disambiguation
    pron: str = ""     # English -> French only: IPA of the French word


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


# Suffix rules (WordNet "morphy") for reducing English inflections to a base word.
_RULES = [("s", ""), ("ses", "s"), ("xes", "x"), ("zes", "z"), ("ches", "ch"), ("shes", "sh"),
          ("men", "man"), ("ies", "y"), ("ves", "f"), ("ves", "fe"), ("es", "e"), ("es", ""),
          ("ed", "e"), ("ed", ""), ("ing", "e"), ("ing", ""), ("er", ""), ("est", ""), ("er", "e"), ("est", "e")]


class View:
    """An alphabetical slice of the dictionary: every entry, or only those that have
    a given part of speech. `ids` are entry ids in ascending (= alphabetical) order."""

    def __init__(self, d: "Dictionary", ids: list[int], pos: str | None):
        self.d, self.ids, self.pos = d, ids, pos
        full = pos is None
        self.keys = d.keys if full else [d.keys[i] for i in ids]
        self.words = d.words if full else [d.words[i] for i in ids]

    def __len__(self) -> int:
        return len(self.ids)

    def pos_of(self, entry_id: int) -> int | None:
        """Row of `entry_id` in this view, or None if it isn't part of it."""
        i = bisect.bisect_left(self.ids, entry_id)
        return i if i < len(self.ids) and self.ids[i] == entry_id else None

    def near(self, entry_id: int) -> int:
        """Row where `entry_id` would be filed (clamped)."""
        return min(bisect.bisect_left(self.ids, entry_id), len(self.ids) - 1)

    def prefix_pos(self, query: str) -> int:
        return min(bisect.bisect_left(self.keys, normalize(query)), len(self.keys) - 1)

    def has_prefix(self, query: str, row: int) -> bool:
        k = normalize(query)
        return bool(k) and self.keys[row].startswith(k)

    def letter_pos(self, letter: str) -> int:
        return min(bisect.bisect_left(self.keys, letter.lower()), len(self.keys) - 1)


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

        by_pos: dict[str, list[int]] = {}
        for eid, pos in self.con.execute("SELECT DISTINCT entry_id, pos FROM senses ORDER BY entry_id"):
            by_pos.setdefault(pos, []).append(eid)
        self._pos_ids = by_pos
        # parts of speech worth a filter entry, most common first
        self.parts_of_speech: list[tuple[str, int]] = sorted(
            ((p, len(v)) for p, v in by_pos.items() if len(v) >= 5), key=lambda t: -t[1])
        self._views: dict[str | None, View] = {}
        meta = dict(self.con.execute("SELECT k, v FROM meta"))
        self.morphy = meta.get("morphy") == "1"   # English dictionary: strip -s/-ed/-ing...

    def __len__(self) -> int:
        return len(self.words)

    def view(self, pos: str | None = None) -> View:
        if pos not in self._views:
            ids = list(range(len(self.words))) if pos is None else self._pos_ids[pos]
            self._views[pos] = View(self, ids, pos)
        return self._views[pos]

    # ---- locating words -------------------------------------------------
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
        if self.morphy:
            q = clean(query)
            for suf, rep in _RULES:
                if q.endswith(suf) and len(q) > len(suf) + 1:
                    stem = q[: len(q) - len(suf)]
                    # "stopped" -> stopp -> stop
                    for cand in (stem + rep, stem[:-1] if not rep and stem[-1] == stem[-2:-1] else None):
                        if cand and cand in self._lower:
                            i = self._lower[cand]
                            return i, f"“{query.strip()}” is a form of {self.words[i]}"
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

    # ---- content --------------------------------------------------------
    def entry(self, index: int) -> Entry:
        rows = self.con.execute(
            "SELECT pos, num, gloss, data FROM senses WHERE entry_id=? ORDER BY rowid", (index,)).fetchall()
        senses = []
        for pos, num, gloss, data in rows:
            d = json.loads(data)
            senses.append(Sense(pos, num, gloss, d.get("tags", []), d.get("ex", []), d.get("syn", []),
                                d.get("ant", []), d.get("head", ""), d.get("ipa", ""), d.get("audio", []),
                                d.get("g", ""), d.get("ctx", ""), d.get("pron", "")))
        etym = self.con.execute("SELECT etym FROM entries WHERE id=?", (index,)).fetchone()[0]
        return Entry(index, self.words[index], etym or "", senses)

    def previews(self, ids: list[int], pos: str | None = None) -> dict[int, tuple[str, str]]:
        """First definition (of the given part of speech, if any) for each entry id."""
        q = ",".join("?" * len(ids))
        sql = f"SELECT entry_id, pos, gloss, MIN(rowid) FROM senses WHERE entry_id IN ({q})"
        args = list(ids)
        if pos:
            sql += " AND pos=?"
            args.append(pos)
        rows = self.con.execute(sql + " GROUP BY entry_id", args).fetchall()
        return {r[0]: (r[1], r[2]) for r in rows}
