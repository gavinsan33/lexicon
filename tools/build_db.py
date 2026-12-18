#!/usr/bin/python3
"""Build data/lexicon.db (French -> English) and data/lexicon_en.db (English -> French)
from English Wiktionary.

Source: the wiktextract extraction published by kaikki.org (one JSON object
per line). Usage:  build_db.py [FRENCH.jsonl] [OUTPUT_DIR]
The English -> French index is derived by reversing the English glosses of the French entries.
With no input path the file is downloaded once into ~/.cache/lexicon/.
Wiktionary text is CC BY-SA 4.0 - see NOTICE.md.
"""
import json, os, re, sqlite3, sys, urllib.request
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


FILLER = {"in", "by", "of", "with", "for", "on", "at", "from", "as", "it", "this", "that", "when", "where",
          "which", "if", "especially", "particularly", "also", "used", "usually", "often", "e.g.", "i.e.", "etc"}
SLANGY = {"informal", "slang", "colloquial", "familiar", "vulgar", "dated", "obsolete", "archaic", "regional",
          "Quebec", "Louisiana", "Belgium", "Switzerland", "Canada", "Acadia", "Africa", "literary", "rare",
          "derogatory", "pejorative", "humorous", "dialectal", "nonstandard", "argot", "Cajun", "poetic",
          "euphemistic", "childish", "hypocoristic", "uncommon", "historical", "figuratively", "ironic"}
ART = re.compile(r"^(a|an|the)\s+", re.I)
# glosses like "alternative spelling of X" / "plural of X" describe a form, not a meaning
FORMISH = re.compile(r"^(?:\w+[ -]){0,2}?(?:form|spelling|variant|alternative|alternate|abbreviation|ellipsis|"
                     r"clipping|contraction|initialism|acronym|synonym|misspelling|diminutive|augmentative|"
                     r"feminine|masculine|plural|participle|inflection|conjugation|obsolete|archaic|"
                     r"nonstandard|apocopic|verlan|romanization|eye)\b", re.I)
GENDER = re.compile(r"[mf](?: or [mf])?(?: by sense)?(?: plural)?(?: invariable)?(?: only)?")


def en_keys(gloss, pos):
    """English words/short phrases a French sense can be looked up under."""
    g = re.sub(r"\s*\([^)]*\)", "", gloss).strip()
    if not g or (FORMISH.match(g) and re.search(r"\bof\b", " ".join(g.split()[:6]))):
        return []
    out = []
    for seg in g.split(";"):
        parts = [x.strip(" .") for x in seg.split(",")]
        art = next((n for n, x in enumerate(parts) if ART.match(x)), None)
        if len(parts) > 1 and art is not None:
            # "water, a liquid that..." -> keep the leading term(s); "a large, strong animal" -> one definition
            parts = parts[:art] if art else [seg.strip(" .")]
        for x in parts:
            if pos == "verb":
                x = re.sub(r"^to\s+", "", x)
            x = ART.sub("", x)
            w = x.split()
            if w and w[0].lower() in FILLER:
                continue
            if 1 <= len(w) <= 3 and len(x) >= 2 and all(re.fullmatch(r"[A-Za-z][A-Za-z'’-]*", t) for t in w):
                out.append(x)
    return out


def gender_of(word, head):
    rest = head[len(word):].split("(")[0].strip() if head.startswith(word) else ""
    return rest if GENDER.fullmatch(rest) else ""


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
    outdir = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(__file__), "..", "data")
    out = os.path.join(outdir, "lexicon.db")
    if not src.exists():
        fetch(src)

    entries = {}   # word -> {"senses": [...], "etym": [...]}
    rev = {}       # (english key lower, pos) -> {french word: (rank, gender, ipa, ctx)}
    rev_disp = {}  # english key lower -> [display form, saw a non-proper-noun sense]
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
                real.append((gl[-1], [t for t in tags if t not in HIDE_TAGS][:3], ex[:2], set(tags)))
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
            gender = gender_of(word, head)
            # common words have many recordings on Wiktionary: a cheap popularity signal for ranking
            popular = min(sum(1 for x in j.get("sounds", []) if x.get("ogg_url")), 10) // 3
            for k, (gloss, tags, ex, alltags) in enumerate(real):
                for key in en_keys(gloss, pos):
                    lk = key.lower()
                    first = en_keys(gloss, pos)[0].lower()  # is this the gloss's headline translation?
                    exact = 0 if first == lk else 1
                    penalty = 1 if alltags & SLANGY else 0
                    multiword = 1 if " " in word else 0
                    rank = (penalty, min(k, 2), -popular, exact, multiword)
                    cand = rev.setdefault((lk, pos), {})
                    if word not in cand or rank < cand[word][0]:
                        cand[word] = (rank, gender, ipa, "" if exact == 0 and len(gloss) < 40 else gloss[:140])
                    disp = rev_disp.setdefault(lk, [key, False])
                    disp[1] = disp[1] or pos != "proper noun"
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
    build_english(rev, rev_disp, os.path.join(outdir, "lexicon_en.db"))


def build_english(rev, rev_disp, out):
    by_key = {}
    for (lk, pos), cands in rev.items():
        by_key.setdefault(lk, {})[pos] = cands
    order = sorted(by_key, key=lambda k: (normalize(k), k))
    if os.path.exists(out):
        os.remove(out)
    con = sqlite3.connect(out)
    con.executescript("""
        CREATE TABLE entries(id INTEGER PRIMARY KEY, word TEXT NOT NULL, key TEXT NOT NULL, etym TEXT);
        CREATE TABLE senses(entry_id INTEGER NOT NULL, pos TEXT, num INTEGER, gloss TEXT, data TEXT);
        CREATE TABLE forms(form TEXT PRIMARY KEY, entry_id INTEGER NOT NULL, note TEXT) WITHOUT ROWID;
        CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);
    """)
    for i, lk in enumerate(order):
        key, lower_ok = rev_disp[lk]
        con.execute("INSERT INTO entries VALUES(?,?,?,?)", (i, lk if lower_ok else key, normalize(lk), ""))
        rows = []
        for pos in sorted(by_key[lk], key=lambda p: RANK.get(p, 99)):
            best = sorted(by_key[lk][pos].items(), key=lambda kv: (kv[1][0], kv[0].lower()))[:12]
            for n, (fr, (_, gender, ipa, ctx)) in enumerate(best, 1):
                rows.append((i, pos, n, fr, json.dumps({"g": gender, "pron": ipa, "ctx": ctx}, ensure_ascii=False)))
        con.executemany("INSERT INTO senses VALUES(?,?,?,?,?)", rows)
    con.execute("CREATE INDEX senses_entry ON senses(entry_id)")
    con.executemany("INSERT INTO meta VALUES(?,?)", [("source", "English Wiktionary via kaikki.org"),
                                                    ("direction", "English -> French"), ("morphy", "1")])
    con.commit()
    con.execute("VACUUM")
    con.close()
    print(f"{len(order):,} English entries -> {out} ({os.path.getsize(out) / 1e6:.1f} MB)")

if __name__ == "__main__":
    main()
