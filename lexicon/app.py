import hashlib
import json
import os
import random
import shutil
import sys
import threading
import urllib.parse
import urllib.request
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk  # noqa: E402

from . import __version__  # noqa: E402
from .db import Dictionary  # noqa: E402

APP_ID = "app.lexicon.Lexicon"
BASE = Path(__file__).resolve().parent
NONE = Gtk.INVALID_LIST_POSITION
ROW_H = 32  # fixed index row height: lets us compute scroll positions exactly
AUDIO_CACHE = Path(GLib.get_user_cache_dir()) / "lexicon" / "audio"
USER_AGENT = "Lexicon-dictionary/1.0 (offline dictionary app)"


def find_db(name: str = "lexicon.db", required: bool = True) -> str | None:
    cands = [os.environ.get("LEXICON_DB") if name == "lexicon.db" else None, BASE.parent / "data" / name,
             Path.home() / ".local/share/lexicon/data" / name, Path("/usr/share/lexicon") / name]
    for c in cands:
        if c and Path(c).exists():
            return str(c)
    if required:
        sys.exit(f"{name} not found. Run tools/build_db.py first.")
    return None


# language code -> (language name, direction label)
LANGS = {"fr": ("French", "French → English"), "en": ("English", "English → French")}
STATE = Path(GLib.get_user_state_dir()) / "lexicon" / "state.json"


class IndexModel(GObject.GObject, Gio.ListModel):
    """Virtual list over every headword: rows are created only when scrolled to."""

    def __init__(self, words):
        super().__init__()
        self.words = words

    def do_get_item_type(self):
        return Gtk.StringObject

    def do_get_n_items(self):
        return len(self.words)

    def do_get_item(self, i):
        return Gtk.StringObject.new(self.words[i]) if 0 <= i < len(self.words) else None


def plural(pos):
    """'noun' -> 'Nouns', 'prepositional phrase' -> 'Prepositional phrases'."""
    w = pos + ("es" if pos.endswith(("x", "s")) else "s")
    return w[0].upper() + w[1:]


def esc(s):
    return GLib.markup_escape_text(s)


def links(words):
    return ", ".join(
        f'<a href="w:{urllib.parse.quote(w)}" title="{esc(w)}">{esc(w)}</a>' for w in words)


class LexiconWindow(Adw.ApplicationWindow):
    def __init__(self, app, dicts: dict[str, Dictionary]):
        super().__init__(application=app, title="Lexicon")
        self.dicts = dicts
        self._committed = None
        self.hist, self.hpos, self.cur, self._busy, self._row_h = [], -1, None, False, 0
        st = self._load_state()
        self.set_default_size(st.get("w", 1000), st.get("h", 700))
        self.lang = st.get("lang") if st.get("lang") in dicts else "fr"
        self.d = d = dicts[self.lang]
        known = [p for p, _ in d.parts_of_speech]
        self.pos_filter = st.get("pos") if st.get("pos") in known else None
        self.view = d.view(self.pos_filter)

        # ---- sidebar: search + alphabetical index
        self.search = Gtk.SearchEntry(placeholder_text=f"Search {LANGS[self.lang][0]} words", hexpand=True)
        self.search.connect("search-changed", self.on_search_changed)
        self.search.connect("activate", self.on_activate)
        kc = Gtk.EventControllerKey()
        kc.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)  # beat the text field's own Ctrl+⌫ / Ctrl+Tab
        kc.connect("key-pressed", self.on_search_key)
        self.search.add_controller(kc)

        az = Gtk.MenuButton(icon_name="view-list-symbolic", tooltip_text="Jump to letter",
                            popover=self._letter_popover())
        row = Gtk.Box(spacing=6)
        row.append(self.search)
        row.append(az)
        self._pos_options = [None] + known
        self.pos_drop = Gtk.DropDown(model=Gtk.StringList.new(self._filter_labels()),
                                     tooltip_text="Filter by part of speech",
                                     selected=self._pos_options.index(self.pos_filter))
        self.pos_drop.connect("notify::selected", self.on_filter)
        bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_start=12, margin_end=12,
                      margin_top=6, margin_bottom=8)
        if len(dicts) > 1:
            self.lang_toggle = Adw.ToggleGroup(homogeneous=True, tooltip_text="Translation direction (Ctrl+Tab)")
            for code, label in (("fr", "FR → EN"), ("en", "EN → FR")):
                self.lang_toggle.add(Adw.Toggle(name=code, label=label))
            self.lang_toggle.set_active_name(self.lang)
            self.lang_toggle.connect("notify::active-name", self.on_lang_toggle)
            bar.append(self.lang_toggle)
        else:
            self.lang_toggle = None
        bar.append(row)
        bar.append(self.pos_drop)

        self.model = IndexModel(self.view.words)
        self.selection = Gtk.SingleSelection(model=self.model, autoselect=False, can_unselect=True)
        self.selection.set_selected(NONE)
        self.selection.connect("notify::selected", self.on_selected)
        fac = Gtk.SignalListItemFactory()
        fac.connect("setup", lambda f, li: li.set_child(
            Gtk.Label(xalign=0, ellipsize=3, height_request=ROW_H, css_classes=["index-row"])))
        fac.connect("bind", lambda f, li: li.get_child().set_label(li.get_item().get_string()))
        self.index_view = Gtk.ListView(model=self.selection, factory=fac, single_click_activate=False,
                                  css_classes=["index-list"])
        self.index_scroll = Gtk.ScrolledWindow(child=self.index_view, vexpand=True)

        side = Adw.ToolbarView()
        sh = Adw.HeaderBar()
        self.side_title = Adw.WindowTitle(title="Lexicon", subtitle=LANGS[self.lang][1])
        sh.set_title_widget(self.side_title)
        self._update_subtitle()
        side.add_top_bar(sh)
        side.add_top_bar(bar)
        side.set_content(self.index_scroll)
        side_page = Adw.NavigationPage(title="Index", child=side)

        # ---- content
        self.page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=28, margin_bottom=40,
                            margin_start=24, margin_end=24)
        clamp = Adw.Clamp(maximum_size=720, child=self.page)
        self.content_scroll = Gtk.ScrolledWindow(child=clamp, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)

        ch = Adw.HeaderBar()
        self.btn_back = Gtk.Button(icon_name="go-previous-symbolic", action_name="win.back", tooltip_text="Back (Alt+←)")
        self.btn_fwd = Gtk.Button(icon_name="go-next-symbolic", action_name="win.forward", tooltip_text="Forward (Alt+→)")
        ch.pack_start(self.btn_back)
        ch.pack_start(self.btn_fwd)
        menu = Gio.Menu()
        menu.append("Random Word", "win.random")
        menu.append("Keyboard Shortcuts", "win.shortcuts")
        menu.append("About Lexicon", "app.about")
        ch.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, primary=True))
        ch.pack_end(Gtk.Button(icon_name="go-down-symbolic", action_name="win.next", tooltip_text="Next word (Ctrl+↓)"))
        ch.pack_end(Gtk.Button(icon_name="go-up-symbolic", action_name="win.prev", tooltip_text="Previous word (Ctrl+↑)"))
        cv = Adw.ToolbarView(content=self.content_scroll)
        cv.add_top_bar(ch)
        content_page = Adw.NavigationPage(title="Definition", child=cv)

        self.split = Adw.NavigationSplitView(sidebar=side_page, content=content_page,
                                             min_sidebar_width=260, max_sidebar_width=340,
                                             sidebar_width_fraction=0.3)
        bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 640sp"))
        bp.add_setter(self.split, "collapsed", True)
        self.add_breakpoint(bp)
        self.toasts = Adw.ToastOverlay(child=self.split)
        self.set_content(self.toasts)
        self._player = None
        self._center_src = 0

        for name, cb in [("back", self.back), ("forward", self.forward),
                         ("prev", lambda *_: self.step(-1)), ("next", lambda *_: self.step(1)),
                         ("random", lambda *_: self.goto(random.choice(self.view.ids))),
                         ("focus-search", lambda *_: (self.split.set_show_content(False),
                                                      self.search.grab_focus())),
                         ("clear-search", self.clear_search),
                         ("swap", lambda *_: self.lang_toggle and self.lang_toggle.set_active_name(
                             "en" if self.lang == "fr" else "fr")),
                         ("shortcuts", self.show_shortcuts)]:
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", cb)
            self.add_action(a)
        self.connect("close-request", self.on_close)
        # type-anywhere: route typing / Backspace to the search box whatever has focus
        self._winkeys = Gtk.EventControllerKey()
        self._winkeys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self._winkeys.connect("key-pressed", self.on_window_key)
        self.add_controller(self._winkeys)

        last = st.get("last")
        if isinstance(last, int) and 0 <= last < len(d):
            self.goto(last)
        else:
            self.show_welcome()
        self._update_nav()
        self.search.grab_focus()

    # ---- state
    def _load_state(self):
        try:
            return json.loads(STATE.read_text())
        except Exception:
            return {}

    def on_close(self, *_):
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps({"w": self.get_width(), "h": self.get_height(), "last": self.cur, "pos": self.pos_filter,
                                     "lang": self.lang}))
        return False

    # ---- navigation
    def goto(self, idx, push=True, note=None, center=True):
        idx = max(0, min(idx, len(self.d) - 1))
        row = self.view.pos_of(idx)  # None when the word isn't in the filtered index
        self._busy = True
        self.selection.set_selected(NONE if row is None else row)
        self._busy = False
        if center:
            self.center(self.view.near(idx) if row is None else row)
        self.cur = idx
        self.show_entry(idx, note)
        if push and (self.hpos < 0 or self.hist[self.hpos] != (self.lang, idx)):
            del self.hist[self.hpos + 1:]
            self.hist.append((self.lang, idx))
            self.hpos = len(self.hist) - 1
        self._update_nav()
        self.split.set_show_content(True)
    def center(self, row):
        """Put index row `row` in the middle of the index column, like a dictionary falling open.
        Rows have a fixed height, so the scroll offset is computed exactly and applied
        directly (re-applied a few times while GTK finishes laying the list out)."""
        self._center_target = row
        if self._center_src:
            GLib.source_remove(self._center_src)
        self._center_tries = 0
        self._center_src = GLib.timeout_add(0, self._center_tick)

    def _center_tick(self):
        adj = self.index_scroll.get_vadjustment()
        page = adj.get_page_size()
        if page > 0:
            v = self._center_target * ROW_H - (page - ROW_H) / 2
            adj.set_value(max(0, min(v, max(0, adj.get_upper() - page))))
        self._center_tries += 1
        if self._center_tries < 4:
            self._center_src = GLib.timeout_add(60, self._center_tick)
        else:
            self._center_src = 0
        return False

    def step(self, delta, push=True):
        """Move `delta` words through the (filtered) index."""
        if self.cur is None:
            return
        row = self.view.pos_of(self.cur)
        if row is None:  # current word is outside the filter: step from where it would be filed
            row = self.view.near(self.cur) + (-1 if delta > 0 else 0)
        self.goto(self.view.ids[max(0, min(row + delta, len(self.view) - 1))], push=push)
    def back(self, *_):
        if self.hpos > 0:
            self.hpos -= 1
            self._go_hist()
    def forward(self, *_):
        if self.hpos < len(self.hist) - 1:
            self.hpos += 1
            self._go_hist()

    def _go_hist(self):
        lang, idx = self.hist[self.hpos]
        self.set_lang(lang)
        self.goto(idx, push=False)
    def _update_nav(self):
        c, ids = self.cur, self.view.ids
        for n, ok in [("back", self.hpos > 0), ("forward", self.hpos < len(self.hist) - 1),
                      ("prev", c is not None and ids[0] < c), ("next", c is not None and ids[-1] > c)]:
            self.lookup_action(n).set_enabled(ok)
    def on_selected(self, sel, _p):
        if self._busy or sel.get_selected() == NONE:
            return
        # clicked a row that is already on screen: don't move the list under the cursor
        self.goto(self.view.ids[sel.get_selected()], center=False)
    # ---- searching
    def on_search_changed(self, entry):
        q = entry.get_text().strip()
        if not q or q == self._committed:
            return
        self._committed = None
        hit = self.d.lookup(q)
        if hit:
            return self.goto(hit[0], push=False, note=hit[1])
        row = self.view.prefix_pos(q)
        if not self.view.has_prefix(q, row):
            self._busy = True
            self.selection.set_selected(NONE)
            self._busy = False
            self.center(row)
            self.cur = None
            self._update_nav()
            return self.show_missing(q)
        self.goto(self.view.ids[row], push=False)
    def on_activate(self, entry):
        q = entry.get_text().strip()
        if not q:
            return
        self._committed = q
        r = self.d.lookup(q)
        if r:
            self.goto(r[0], note=r[1])
        else:
            row = self.view.prefix_pos(q)
            if self.view.has_prefix(q, row):
                self.goto(self.view.ids[row])
            else:
                self.show_missing(q)
        entry.select_region(0, -1)
    def on_search_key(self, _c, keyval, _kc, state):
        if state & Gdk.ModifierType.CONTROL_MASK:
            if keyval == Gdk.KEY_BackSpace:
                self.clear_search()
                return True
            if keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
                self.activate_action("win.swap", None)
                return True
        moves = {Gdk.KEY_Down: 1, Gdk.KEY_Up: -1, Gdk.KEY_Page_Down: 12, Gdk.KEY_Page_Up: -12}
        if keyval not in moves:
            return False
        if self.cur is None:
            self.goto(self.view.ids[self.view.prefix_pos(self.search.get_text())], push=False)
        else:
            self.step(moves[keyval], push=False)
        return True

    def _set_index(self):
        """Point the sidebar at the current view. A fresh selection model is used on purpose:
        SingleSelection.set_model() calls our Python get_item() for every row (~0.9 s for 90k
        words), whereas a new selection handed to the ListView is lazy and costs ~25 ms."""
        self.selection = Gtk.SingleSelection(model=IndexModel(self.view.words), autoselect=False,
                                             can_unselect=True)
        self.selection.set_selected(NONE)
        self.selection.connect("notify::selected", self.on_selected)
        self.index_view.set_model(self.selection)

    def _filter_labels(self):
        return ["All parts of speech"] + [f"{plural(p)}  ·  {n:,}" for p, n in self.d.parts_of_speech]

    def set_lang(self, lang):
        """Switch dictionary direction (fr = French → English, en = English → French)."""
        if lang == self.lang:
            return
        self.lang, self.d = lang, self.dicts[lang]
        self.pos_filter, self.view = None, self.d.view(None)
        self.cur = None
        if self.lang_toggle and self.lang_toggle.get_active_name() != lang:
            self.lang_toggle.handler_block_by_func(self.on_lang_toggle)
            self.lang_toggle.set_active_name(lang)
            self.lang_toggle.handler_unblock_by_func(self.on_lang_toggle)
        self._set_index()
        self._pos_options = [None] + [p for p, _ in self.d.parts_of_speech]
        self.pos_drop.handler_block_by_func(self.on_filter)
        self.pos_drop.set_model(Gtk.StringList.new(self._filter_labels()))
        self.pos_drop.set_selected(0)
        self.pos_drop.handler_unblock_by_func(self.on_filter)
        self.search.set_placeholder_text(f"Search {LANGS[lang][0]} words")
        self._update_subtitle()
        self.center(0)
        self._update_nav()

    def on_lang_toggle(self, group, _p):
        lang = group.get_active_name()
        if not lang or lang == self.lang:
            return
        self.set_lang(lang)
        if self.search.get_text().strip():  # carry the typed word across: "horse" -> cheval
            self._committed = None
            self.on_activate(self.search)
        else:
            self.show_welcome()

    def open_word(self, lang, word):
        """Open `word` in the given direction's dictionary (used by cross-dictionary links)."""
        self.set_lang(lang)
        r = self.d.lookup(word)
        if r:
            self.goto(r[0], note=r[1])

    def on_window_key(self, ctrl, keyval, _keycode, state):
        """Typing and Backspace always reach the search box, even when it isn't focused."""
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK |
                    Gdk.ModifierType.SUPER_MASK | Gdk.ModifierType.META_MASK):
            return False  # shortcuts
        focus = self.get_focus()
        if isinstance(focus, Gtk.Editable):
            return False  # already typing into a text field
        text = self.search.get_text()
        sel = self.search.get_selection_bounds()  # () when nothing is selected
        ch = chr(Gdk.keyval_to_unicode(keyval)) if Gdk.keyval_to_unicode(keyval) else ""

        if keyval == Gdk.KEY_BackSpace:
            if sel:
                new, pos = text[:sel[0]] + text[sel[1]:], sel[0]
            else:
                new, pos = text[:-1], max(0, len(text) - 1)
        elif ch.isprintable() and ch and not (ch == " " and not text):
            # a leading space is left alone so Space still activates a focused button
            new, pos = (text[:sel[0]] + ch + text[sel[1]:], sel[0] + 1) if sel else (text + ch, len(text) + 1)
        elif 0xFE50 <= keyval <= 0xFE8F or keyval == Gdk.KEY_Multi_key:
            # dead keys / Compose (é, ç on a French layout): let the text field's input method handle it
            self.search.get_delegate().grab_focus_without_selecting()
            self.search.set_position(-1)
            return ctrl.forward(self.search.get_delegate())
        else:
            return False

        self.search.get_delegate().grab_focus_without_selecting()
        self.search.set_text(new)
        self.search.set_position(pos)
        return True

    def clear_search(self, *_):
        """Empty the search box and put the cursor in it (the entry on screen is left as is)."""
        self._committed = None
        self.search.set_text("")
        self.search.grab_focus()

    def on_filter(self, drop, _p):
        pos = self._pos_options[drop.get_selected()]
        if pos == self.pos_filter:
            return
        self.pos_filter, self.view = pos, self.d.view(pos)
        self._set_index()
        self._update_subtitle()
        if self.cur is not None:
            self.goto(self.cur, push=False)  # re-select, re-centre and re-render under the new filter
        else:
            self.center(0)
            self._update_nav()

    def _update_subtitle(self):
        self.side_title.set_subtitle(LANGS[self.lang][1] if not self.pos_filter
                                     else f"{plural(self.pos_filter)} · {len(self.view):,}")
    def _letter_popover(self):
        grid = Gtk.Grid(row_spacing=4, column_spacing=4, margin_top=8, margin_bottom=8,
                        margin_start=8, margin_end=8)
        for n, ch in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ"):
            b = Gtk.Button(label=ch, css_classes=["flat"])
            b.connect("clicked", lambda _b, c=ch: (pop.popdown(), self.goto(self.view.ids[self.view.letter_pos(c)])))
            grid.attach(b, n % 6, n // 6, 1, 1)
        pop = Gtk.Popover(child=grid)
        return pop

    # ---- rendering
    def _clear(self):
        while (c := self.page.get_first_child()):
            self.page.remove(c)
        self.content_scroll.get_vadjustment().set_value(0)

    def show_welcome(self):
        self._clear()
        sp = Adw.StatusPage(icon_name="accessories-dictionary-symbolic", title="Lexicon",
                            description=f"{LANGS[self.lang][1]} · {len(self.d):,} words, fully offline.\nStart typing to search.")
        b = Gtk.Button(label="Random Word", halign=Gtk.Align.CENTER, css_classes=["pill", "suggested-action"],
                       action_name="win.random")
        sp.set_child(b)
        self.page.append(sp)

    def show_missing(self, q):
        self._clear()
        sp = Adw.StatusPage(icon_name="system-search-symbolic", title=f"No entry for “{q}”",
                            description="The index on the left is open at the nearest alphabetical position.")
        sugg = self.d.suggest(q)
        if sugg:
            fb = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, halign=Gtk.Align.CENTER,
                             max_children_per_line=4, homogeneous=False)
            for i in sugg:
                b = Gtk.Button(label=self.d.words[i], css_classes=["pill"])
                b.connect("clicked", lambda _b, i=i: self.goto(i))
                fb.append(b)
            sp.set_child(fb)
            sp.set_description("Did you mean one of these?")
        self.page.append(sp)

    def on_link(self, _label, uri):
        if uri.startswith("w:"):
            r = self.d.lookup(urllib.parse.unquote(uri[2:]))
            if r:
                self.goto(r[0], note=r[1])
            return True
        if uri.startswith("fr:"):  # a French translation in an English entry -> its French entry
            self.open_word("fr", urllib.parse.unquote(uri[3:]))
            return True
        return False
    def _label(self, text, classes=(), markup=False, **kw):
        l = Gtk.Label(wrap=True, wrap_mode=2, xalign=0, selectable=True, css_classes=list(classes), **kw)
        (l.set_markup if markup else l.set_label)(text)
        if markup:
            l.connect("activate-link", self.on_link)
        return l

    def show_entry(self, idx, note=None):
        e = self.d.entry(idx)
        self._clear()
        p = self.page
        row = self.view.pos_of(idx)
        where = (f"entry {idx + 1:,} of {len(self.d):,}" if not self.pos_filter or row is None
                 else f"{row + 1:,} of {len(self.view):,} {plural(self.pos_filter).lower()}")
        p.append(Gtk.Label(label=f"{e.word[0].upper()} · {where}", xalign=0, css_classes=["eyebrow"]))
        p.append(self._label(e.word, ["headword"]))
        if note:
            p.append(Gtk.Label(label=note, xalign=0, wrap=True, css_classes=["dim-label"], margin_top=4))
        audio = e.audio()
        if audio:
            fb = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=False, margin_top=10,
                             max_children_per_line=4, column_spacing=6, row_spacing=6, halign=Gtk.Align.START)
            for url, label in audio:
                btn = Gtk.Button(child=Adw.ButtonContent(icon_name="audio-volume-high-symbolic",
                                                         label=label or "Listen"),
                                 css_classes=["pill"], tooltip_text="Play pronunciation (needs internet the first time)")
                btn.connect("clicked", lambda b, u=url: self.play_audio(u, b))
                fb.append(btn)
            p.append(fb)
        groups = e.groups()
        if self.pos_filter:  # lead with the part of speech being filtered
            groups.sort(key=lambda g: g[0] != self.pos_filter)
        for pos, senses in groups:
            hd = Gtk.Box(spacing=10, margin_top=18, margin_bottom=6)
            hd.append(Gtk.Label(label=pos, xalign=0, css_classes=["pos"]))
            first = senses[0]
            sub = "  ".join(x for x in (first.head, first.ipa) if x)
            if sub:
                hd.append(Gtk.Label(label=sub, xalign=0, valign=Gtk.Align.END, wrap=True, selectable=True,
                                    css_classes=["pos-sub"]))
            p.append(hd)
            for s in senses:
                col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
                if self.lang == "en":
                    gender = f' <span alpha="55%">{esc(s.gender)}</span>' if s.gender else ""
                    pron = f' <span alpha="55%">{esc(s.pron)}</span>' if s.pron else ""
                    col.append(self._label(f'<a href="fr:{urllib.parse.quote(s.gloss)}" title="Open {esc(s.gloss)}">'
                                           f'<big><b>{esc(s.gloss)}</b></big></a>{gender}{pron}',
                                           ["gloss"], markup=True))
                    if s.ctx:
                        col.append(self._label(esc(s.ctx), ["example"], markup=True))
                else:
                    tags = f'<i><span alpha="60%">({esc(", ".join(s.tags))})</span></i> ' if s.tags else ""
                    col.append(self._label(tags + esc(s.gloss), ["gloss"], markup=True))
                    for fr, en in s.examples:
                        col.append(self._label(f"<i>{esc(fr)}</i>" + (f'\n<span alpha="60%">{esc(en)}</span>' if en else ""),
                                               ["example"], markup=True))
                    for title, ws in (("synonyms", s.synonyms), ("antonyms", s.antonyms)):
                        if ws:
                            col.append(self._label(f'<span alpha="55%">{title}</span>  {links(ws)}',
                                                   ["meta"], markup=True))
                row = Gtk.Box(spacing=10, margin_bottom=12, valign=Gtk.Align.START)
                row.append(Gtk.Label(label=f"{s.num}.", xalign=1, yalign=0, width_chars=3,
                                     css_classes=["sense-num", "gloss"]))
                row.append(col)
                p.append(row)
        if e.etymology:
            p.append(Gtk.Label(label="ETYMOLOGY", xalign=0, css_classes=["nearby-title"], margin_bottom=6))
            p.append(self._label(e.etymology, ["example"]))
        self._nearby(idx)

    def _nearby(self, idx):
        row = self.view.pos_of(idx)
        base = self.view.near(idx) if row is None else row
        ids = self.view.ids[max(0, base - 4):base + 5]
        if row is None:
            ids = sorted(set(ids) | {idx})
        prev = self.d.previews(ids, self.pos_filter)
        if idx not in prev:
            prev.update(self.d.previews([idx]))
        title = "NEARBY IN THE DICTIONARY" if not self.pos_filter else f"NEARBY · {plural(self.pos_filter).upper()}"
        self.page.append(Gtk.Label(label=title, xalign=0, css_classes=["nearby-title"], margin_bottom=8))
        lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        for i in ids:
            pos, gloss = prev.get(i, ("", ""))
            r = Adw.ActionRow(title=self.d.words[i], subtitle=f"{pos}  ·  {gloss}", use_markup=False,
                              subtitle_lines=1, activatable=(i != idx))
            if i == idx:
                r.add_css_class("current-word")
            else:
                r.add_suffix(Gtk.Image(icon_name="go-next-symbolic", css_classes=["dim-label"]))
                r.connect("activated", lambda _r, i=i: self.goto(i))
            lb.append(r)
        self.page.append(lb)
    # ---- pronunciation audio (the only online feature; clips are cached afterwards)
    def toast(self, msg):
        self.toasts.add_toast(Adw.Toast.new(msg))

    def play_audio(self, url, btn):
        path = AUDIO_CACHE / (hashlib.sha1(url.encode()).hexdigest() + ".ogg")
        if path.exists():
            return self._play_file(path)
        btn.set_sensitive(False)

        def work():
            err = None
            try:
                AUDIO_CACHE.mkdir(parents=True, exist_ok=True)
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=10) as r:
                    data = r.read()
                tmp = path.with_suffix(".part")
                tmp.write_bytes(data)
                tmp.rename(path)
            except Exception as ex:  # offline, DNS failure, HTTP error...
                err = ex
            GLib.idle_add(done, err)

        def done(err):
            btn.set_sensitive(True)
            if err:
                self.toast("Pronunciation audio needs an internet connection")
            else:
                self._play_file(path)
            return False

        threading.Thread(target=work, daemon=True).start()

    def _play_file(self, path):
        player = shutil.which("pw-play") or shutil.which("paplay")
        if not player:
            return self.toast("No audio player found — install pipewire-utils")
        if self._player:
            self._player.force_exit()
        self._player = Gio.Subprocess.new([player, str(path)], Gio.SubprocessFlags.NONE)

    def show_shortcuts(self, *_):
        d = Adw.AlertDialog(heading="Keyboard Shortcuts", body=(
            "Type anywhere\tSearch\nEnter\tOpen word or conjugated form\n↑ ↓  (in search)\tPrevious / next word\n"
            "Ctrl+F\tFocus search\nCtrl+⌫\tClear search\nAlt+←  Alt+→\tBack / forward\nCtrl+↑  Ctrl+↓\tPrevious / next word\n"
            "Ctrl+R\tRandom word\nCtrl+Tab  Ctrl+T\tSwap direction (FR↔EN)\nCtrl+Q\tQuit"))
        d.add_response("ok", "Close")
        d.present(self)


class LexiconApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)
        self.d = None

    def do_startup(self):
        Adw.Application.do_startup(self)
        css = Gtk.CssProvider()
        css.load_from_path(str(BASE / "style.css"))
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        for name, cb in (("about", self.about), ("quit", lambda *_: self.quit())):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", cb)
            self.add_action(a)
        for act, keys in {"app.quit": ["<Ctrl>q"], "win.focus-search": ["<Ctrl>f", "<Ctrl>l"],
                          "win.back": ["<Alt>Left"], "win.forward": ["<Alt>Right"],
                          "win.prev": ["<Ctrl>Up"], "win.next": ["<Ctrl>Down"],
                          "win.random": ["<Ctrl>r"], "win.swap": ["<Ctrl>t", "<Ctrl>Tab", "<Ctrl><Shift>Tab"],
                          "win.clear-search": ["<Ctrl>BackSpace"]}.items():
            self.set_accels_for_action(act, keys)

    def do_activate(self):
        win = self.props.active_window
        if not win:
            if self.d is None:
                self.d = {"fr": Dictionary(find_db())}
                en = find_db("lexicon_en.db", required=False)
                if en:
                    self.d["en"] = Dictionary(en)
            win = LexiconWindow(self, self.d)
        win.present()

    def about(self, *_):
        a = Adw.AboutDialog(application_name="Lexicon", application_icon=APP_ID, version=__version__,
                            developer_name="Lexicon", license_type=Gtk.License.MIT_X11,
                            comments="A fast, fully offline French ↔ English dictionary.\n\nDefinitions from English Wiktionary "
                                     "(via kaikki.org), licensed CC BY-SA 4.0.")
        a.present(self.props.active_window)


def main():
    return LexiconApp().run(sys.argv)
