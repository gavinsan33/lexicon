#!/usr/bin/python3
"""Build data/lexicon.db (French -> English) from English Wiktionary.

Source: the wiktextract extraction published by kaikki.org (one JSON object
per line). Usage:  build_db.py [FRENCH.jsonl] [OUTPUT.db]
With no input path the file is downloaded once into ~/.cache/lexicon/.
Wiktionary text is CC BY-SA 4.0 - see NOTICE.md.
"""
import json, os, sqlite3, sys, urllib.request
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from lexicon.db import normalize  # noqa: E402

URL = "https://kaikki.org/dictionary/French/kaikki.org-dictionary-French.jsonl"
POS_NAME = {"adj": "adjective", "adv": "adverb", "intj": "interjection", "prep": "preposition",
            "pron": "pronoun", "name": "proper noun", "conj": "conjunction", "det": "determiner",
            "num": "numeral", "prep_phrase": "prepositional phrase"}
RANK = {n: i for i, n in enumerate(["noun", "verb", "adjective", "adverb", "pronoun", "preposition",
                                    "conjunction", "determiner", "interjection", "proper noun"])}
COMMONS = "https://upload.wikimedia.org/wikipedia/commons/"
HIDE_TAGS = {"form-of", "alt-of", "no-gloss", "masculine", "feminine", "error-unrecognized-form"}


def fetch(dest: Path):
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    print(f"Downloading {URL}")
    with urllib.request.urlopen(URL) as r, open(tmp, "wb") as f:
        total, done = int(r.headers.get("Content-Length", 0)), 0
        while chunk := r.read(1 << 20):
            f.write(chunk)
            done += len(chunk)
            print(f"\r  {done / 1e6:.0f}/{total / 1e6:.0f} MB", end="", flush=True)
    print()
    tmp.rename(dest)


def main():
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.home() / ".cache/lexicon/french.jsonl"
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(__file__), "..", "data", "lexicon.db")
    if not src.exists():
        fetch(src)

    entries = {}   # word -> {"senses": [...], "etym": [...]}
    forms = []     # (inflected form, base word, description)
    with open(src, encoding="utf-8") as f:
        for line in f:
            j = json.loads(line)
            word, pos = j["word"], POS_NAME.get(j["pos"], j["pos"])
            if not word[0].isalpha() or "+" in word:
                continue  # drop numbers, symbols, Braille, leading-hyphen suffixes
            real = []
            for s in j.get("senses", []):
                gl, tags = s.get("glosses"), s.get("tags", [])
                if not gl or "no-gloss" in tags:
                    continue
                if s.get("form_of") and "form-of" in tags:
                    forms.append((word, s["form_of"][0]["word"], " ".join(gl) if gl[0].endswith(":") else gl[0]))
                    continue
                ex = [[e["text"], e.get("english") or e.get("translation") or ""]
                      for e in s.get("examples", []) if e.get("text")]
                ex.sort(key=lambda e: not e[1])
                real.append((gl[-1], [t for t in tags if t not in HIDE_TAGS][:3], ex[:2]))
            if not real:
                continue
            e = entries.setdefault(word, {"senses": [], "etym": [], "n": defaultdict(int)})
            head = (j.get("head_templates") or [{}])[0].get("expansion", "")
            ipa = next((x["ipa"] for x in j.get("sounds", []) if x.get("ipa")), "")
            audio, seen = [], set()
            for x in j.get("sounds", []):
                u = x.get("ogg_url") or ""
                if u.startswith(COMMONS):
                    label = ", ".join(x.get("tags", []) + ([x["note"]] if x.get("note") else []))
                    if label not in seen or not label:
                        seen.add(label)
                        audio.append([u[len(COMMONS):], label])
            audio = audio[:3]
            syn = [x["word"] for x in j.get("synonyms", []) if x.get("word")][:8]
            ant = [x["word"] for x in j.get("antonyms", []) if x.get("word")][:8]
            for k, (gloss, tags, ex) in enumerate(real):
                e["n"][pos] += 1
                d = {"tags": tags, "ex": ex}
                if k == 0:
                    d.update(head=head, ipa=ipa, syn=syn, ant=ant, audio=audio)
                e["senses"].append((RANK.get(pos, 99), len(e["senses"]), pos, e["n"][pos], gloss, d))
            et = (j.get("etymology_text") or "").strip()
            if et and et not in e["etym"] and len(e["etym"]) < 2:
                e["etym"].append(et[:700])

    order = sorted(entries, key=lambda w: (normalize(w), w != w.lower(), w))
    ids = {w: i for i, w in enumerate(order)}
    if os.path.exists(out):
        os.remove(out)
    con = sqlite3.connect(out)
    con.executescript("""
        CREATE TABLE entries(id INTEGER PRIMARY KEY, word TEXT NOT NULL, key TEXT NOT NULL, etym TEXT);
        CREATE TABLE senses(entry_id INTEGER NOT NULL, pos TEXT, num INTEGER, gloss TEXT, data TEXT);
        CREATE TABLE forms(form TEXT PRIMARY KEY, entry_id INTEGER NOT NULL, note TEXT) WITHOUT ROWID;
        CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);
    """)
    for w in order:
        e, i = entries[w], ids[w]
        con.execute("INSERT INTO entries VALUES(?,?,?,?)", (i, w, normalize(w), "\n\n".join(e["etym"])))
        # renumber per part of speech after sorting by (pos rank, original order)
        cnt = defaultdict(int)
        rows = []
        for _, _, pos, _, gloss, d in sorted(e["senses"], key=lambda s: (s[0], s[1])):
            cnt[pos] += 1
            rows.append((i, pos, cnt[pos], gloss, json.dumps(d, ensure_ascii=False)))
        con.executemany("INSERT INTO senses VALUES(?,?,?,?,?)", rows)

    fm = {}
    for form, base, note in forms:
        b = base if base in ids else base.lower()
        if b in ids:
            ent = fm.setdefault(form.lower(), [ids[b], []])
            if note not in ent[1] and len(ent[1]) < 3:
                ent[1].append(note)
    con.executemany("INSERT OR IGNORE INTO forms VALUES(?,?,?)",
                    [(f, v[0], "; ".join(v[1])) for f, v in fm.items()])
    con.execute("CREATE INDEX senses_entry ON senses(entry_id)")
    con.executemany("INSERT INTO meta VALUES(?,?)", [("source", "English Wiktionary via kaikki.org"),
                                                    ("direction", "French -> English")])
    con.commit()
    con.execute("VACUUM")
    con.close()
    print(f"{len(order):,} entries, {len(fm):,} inflected forms -> {out} ({os.path.getsize(out) / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
