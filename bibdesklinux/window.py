"""The main window: groups | entries | details."""
from __future__ import annotations

import os
from typing import Callable, List, Optional

from gi.repository import Adw, Gio, GLib, GObject, Gtk

from .library import Entry, Library, LibraryError
from .tex import fold

LIBRARY, STATIC, SMART, KEYWORD = "library", "static", "smart", "keyword"


class Row(GObject.Object):
    """An entry in the list models."""
    __gtype_name__ = "BDLRow"

    def __init__(self, entry: Entry):
        super().__init__()
        self.entry = entry


class GroupRow(Gtk.ListBoxRow):
    def __init__(self, kind: str, name: str, label: str, icon: str):
        super().__init__()
        self.kind, self.name = kind, name
        box = Gtk.Box(spacing=8, margin_start=6, margin_end=6, margin_top=4, margin_bottom=4)
        box.append(Gtk.Image.new_from_icon_name(icon))
        self.label = Gtk.Label(label=label, xalign=0, hexpand=True, ellipsize=3)
        box.append(self.label)
        self.count = Gtk.Label(xalign=1)
        self.count.add_css_class("count")
        box.append(self.count)
        self.set_child(box)


def _heading(text: str) -> Gtk.ListBoxRow:
    row = Gtk.ListBoxRow(selectable=False, activatable=False)
    lab = Gtk.Label(label=text, xalign=0, margin_start=8)
    lab.add_css_class("sidebar-heading")
    row.set_child(lab)
    return row


def _natural(s: str):
    import re
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", fold(s).lower())]


COLUMNS = [
    # title, getter, sort key, expand, width
    ("Cite Key", lambda e: e.key, lambda e: e.key.lower(), False, 170),
    ("Authors", lambda e: e.authors_short(2), lambda e: fold(e.people[0].last if e.people else "").lower(),
     False, 170),
    ("Year", lambda e: e.year, lambda e: e.year, False, 50),
    ("Title", lambda e: e.title, lambda e: fold(e.title).lower(), True, 300),
    ("Journal", lambda e: e.container, lambda e: fold(e.container).lower(), False, 140),
    ("Added", lambda e: e.date_added[:10], lambda e: e.date_added, False, 90),
]


class Window(Adw.ApplicationWindow):
    def __init__(self, app, path: Optional[str]):
        super().__init__(application=app)
        self.app = app
        self.settings = app.settings
        self.lib: Optional[Library] = None
        self.group = (LIBRARY, "")
        self.group_members: Optional[set] = None
        self.search_terms: List[str] = []
        self._watch = 0
        w = self.settings.get("window") or {}
        self.set_default_size(w.get("width", 1300), w.get("height", 800))
        if w.get("maximized"):
            self.maximize()
        self.set_title("BibDesk Linux")

        self.toasts = Adw.ToastOverlay()
        self.set_content(self.toasts)
        self.stack = Gtk.Stack()
        self.toasts.set_child(self.stack)

        # empty state
        tv0 = Adw.ToolbarView()
        tv0.add_top_bar(Adw.HeaderBar())
        status = Adw.StatusPage(title="No Library Open", icon_name="accessories-dictionary-symbolic",
                                description="Open a BibDesk library (.bib file).")
        btn = Gtk.Button(label="Open Library…", halign=Gtk.Align.CENTER)
        btn.add_css_class("pill")
        btn.add_css_class("suggested-action")
        btn.connect("clicked", lambda *_: self.on_open())
        status.set_child(btn)
        tv0.set_content(status)
        self.stack.add_named(tv0, "empty")

        # the library view
        self.split = Adw.OverlaySplitView(sidebar_width_fraction=0.2, min_sidebar_width=180, max_sidebar_width=300)
        tv = Adw.ToolbarView()
        tv.set_content(self.split)
        self.header = Adw.HeaderBar()
        tv.add_top_bar(self.header)
        self.banner = Adw.Banner(revealed=False)
        tv.add_top_bar(self.banner)
        self.stack.add_named(tv, "library")

        toggle = Gtk.ToggleButton(icon_name="sidebar-show-symbolic", tooltip_text="Show Groups (F9)", active=True)
        toggle.bind_property("active", self.split, "show-sidebar", GObject.BindingFlags.BIDIRECTIONAL)
        self.header.pack_start(toggle)
        self.add_button = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="New Entry (Ctrl+N)",
                                     action_name="win.new-entry")
        self.header.pack_start(self.add_button)

        self.search = Gtk.SearchEntry(placeholder_text="Search all fields", width_chars=40)
        self.search.connect("search-changed", self.on_search)
        self.header.set_title_widget(self.search)
        menu = Gio.Menu()
        sec = Gio.Menu()
        sec.append("New Entry", "win.new-entry")
        sec.append("New Entry from BibTeX…", "win.paste-bibtex")
        sec.append("New Static Group…", "win.new-group")
        sec.append("Undo Last Change", "win.undo")
        menu.append_section(None, sec)
        sec = Gio.Menu()
        sec.append("Open Library…", "win.open")
        self.recent_menu = Gio.Menu()
        sec.append_submenu("Open Recent", self.recent_menu)
        sec.append("Reload", "win.reload")
        sec.append("Show Library in Files", "win.show-library")
        menu.append_section(None, sec)
        sec = Gio.Menu()
        sec.append("Preferences", "win.preferences")
        sec.append("Keyboard Shortcuts", "win.show-help-overlay")
        sec.append("About BibDesk Linux", "app.about")
        menu.append_section(None, sec)
        self.header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                            tooltip_text="Main Menu", primary=True))

        # sidebar
        self.groups = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.groups.add_css_class("navigation-sidebar")
        self.groups.connect("row-selected", self.on_group_selected)
        sw = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=self.groups)
        self.split.set_sidebar(sw)

        # entries
        self.store = Gio.ListStore(item_type=Row)
        self.filter = Gtk.CustomFilter.new(self._match)
        self.filtered = Gtk.FilterListModel(model=self.store, filter=self.filter)
        self.columns = Gtk.ColumnView(show_column_separators=False, show_row_separators=False,
                                      reorderable=True)
        self.columns.add_css_class("data-table")
        self.sorted = Gtk.SortListModel(model=self.filtered, sorter=self.columns.get_sorter())
        self.selection = Gtk.MultiSelection(model=self.sorted)
        self.selection.connect("selection-changed", lambda *_: self.on_selection())
        self.columns.set_model(self.selection)
        self.columns.connect("activate", lambda cv, pos: self.on_activate(pos))
        self._cols = {}
        for title, get, key, expand, width in COLUMNS:
            self._cols[title] = self._add_column(title, get, key, expand, width)
        self.columns.sort_by_column(self._cols["Added"], Gtk.SortType.DESCENDING)
        lsw = Gtk.ScrolledWindow(child=self.columns, vexpand=True, hexpand=True)

        from .details import Details
        self.details = Details(self)
        self.paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL, start_child=lsw, end_child=self.details,
                               resize_start_child=True, resize_end_child=False, shrink_end_child=False)
        self.paned.set_position(w.get("paned", 760))
        self.split.set_content(self.paned)

        self.count = Gtk.Label(xalign=0, margin_start=12, margin_top=4, margin_bottom=4)
        self.count.add_css_class("count")
        bottom = Gtk.Box()
        bottom.append(self.count)
        tv.add_bottom_bar(bottom)

        self._actions()
        self.connect("close-request", self.on_close)
        self.stack.set_visible_child_name("empty")
        self.update_recent()
        if path:
            self.open_library(path)
        if app.screenshot:
            sel = os.environ.get("BDL_TEST_SELECT")
            if sel:
                GLib.timeout_add(500, lambda: self.select_keys(sel.split(",")) and False)
            GLib.timeout_add(1500, self._screenshot)

    # ------------------------------------------------------------ actions
    def _actions(self):
        acts = {
            "open": (self.on_open, "<Ctrl>o"),
            "reload": (lambda *_: self.reload(force=True), "<Ctrl>r"),
            "find": (lambda *_: self.search.grab_focus(), "<Ctrl>f"),
            "show-library": (self.on_show_library, None),
            "preferences": (self.on_preferences, "<Ctrl>comma"),
            "toggle-sidebar": (lambda *_: self.split.set_show_sidebar(not self.split.get_show_sidebar()), "F9"),
            "undo": (self.on_undo, None),
        }
        for name, (cb, accel) in acts.items():
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", lambda act, p, cb=cb: cb())
            self.add_action(a)
            if accel:
                self.app.set_accels_for_action(f"win.{name}", [accel])
        a = Gio.SimpleAction.new("open-recent", GLib.VariantType.new("s"))
        a.connect("activate", lambda act, p: self.open_library(p.get_string()))
        self.add_action(a)
        # editing actions live in editing.py
        from .editing import install_actions
        install_actions(self)

    def update_recent(self):
        self.recent_menu.remove_all()
        for p in self.settings["recent"]:
            if os.path.isfile(p):
                self.recent_menu.append(os.path.basename(p) + "  —  " + os.path.dirname(p).replace(
                    os.path.expanduser("~"), "~"), f"win.open-recent('{p}')" if "'" not in p else "")

    def toast(self, text: str, timeout: int = 4):
        t = Adw.Toast(title=GLib.markup_escape_text(text), timeout=timeout)
        if getattr(self, "offer_undo", False):  # the message of a change just written
            self.offer_undo = False
            t.set_button_label("Undo")
            t.set_action_name("win.undo")
            t.set_timeout(8)
        self.toasts.add_toast(t)

    def on_undo(self):
        if not self.lib or self.details.dirty():
            return
        keys = self.selected_keys()
        try:
            self.lib.undo()
        except LibraryError as e:
            self.error("Not undone", str(e))
            return
        self.refresh(keys)
        self.toast("Undone")

    def error(self, title: str, text: str):
        d = Adw.AlertDialog(heading=title, body=text)
        d.add_response("ok", "OK")
        d.present(self)

    # ------------------------------------------------------------ opening
    def on_open(self):
        dlg = Gtk.FileDialog(title="Open BibDesk Library")
        f = Gtk.FileFilter()
        f.set_name("BibTeX libraries")
        f.add_pattern("*.bib")
        filters = Gio.ListStore(item_type=Gtk.FileFilter)
        filters.append(f)
        dlg.set_filters(filters)
        if self.lib:
            dlg.set_initial_folder(Gio.File.new_for_path(self.lib.dir))

        def done(d, res):
            try:
                gf = d.open_finish(res)
            except GLib.Error:
                return
            if gf and gf.get_path():
                if self.lib:
                    self.app.new_window(gf.get_path())
                else:
                    self.open_library(gf.get_path())
        dlg.open(self, None, done)

    def open_library(self, path: str):
        try:
            lib = Library(path, self.settings)
        except LibraryError as e:
            self.error("The library could not be opened", str(e))
            return
        self.lib = lib
        self.settings.add_recent(lib.path)
        self.settings.save()
        self.update_recent()
        self.set_title(f"{lib.name} — BibDesk Linux")
        self.stack.set_visible_child_name("library")
        self.fill_groups()
        self.fill_entries()
        self.update_banner()
        if self._watch:
            GLib.source_remove(self._watch)
        self._watch = GLib.timeout_add_seconds(2, self._check_disk)
        dup = lib.duplicate_keys()
        if dup:
            self.toast(f"{len(dup)} cite keys are used twice: {', '.join(dup[:3])}…")

    def _check_disk(self):
        if self.lib and self.lib.changed_on_disk():
            self.reload()
        return True

    def reload(self, force: bool = False):
        if not self.lib:
            return
        if self.details.dirty():
            if not force:
                self.banner.set_title("The library changed on disk. Your unsaved edit will be checked "
                                      "against the new version when you save.")
                self.banner.set_revealed(True)
                return
        keys = self.selected_keys()
        try:
            self.lib.reload()
        except LibraryError as e:
            self.error("The library could not be reloaded", str(e))
            return
        self.refresh(keys)
        self.toast("The library changed on disk and was reloaded" if not force else "Reloaded")

    def refresh(self, select_keys: Optional[List[str]] = None, keep_scroll: bool = True):
        """Rebuild the views after the library changed (selection kept by cite key)."""
        self.fill_groups(keep=True)
        self.fill_entries(select_keys)
        self.update_banner()

    def update_banner(self):
        why = None
        if self.lib:
            why = self.lib.blocked() if self.settings.get("check_syncthing", True) else None
        if why:
            self.banner.set_title(why[0].upper() + why[1:] + ". Changes are not saved until then.")
            self.banner.set_revealed(True)
        else:
            self.banner.set_revealed(False)

    def on_show_library(self):
        if self.lib:
            Gtk.FileLauncher(file=Gio.File.new_for_path(self.lib.path)).open_containing_folder(self, None, None)

    def on_preferences(self):
        from .prefs import Preferences
        Preferences(self).present(self)

    # ------------------------------------------------------------ groups
    def fill_groups(self, keep: bool = False):
        lib = self.lib
        cur = self.group
        lb = self.groups
        while (r := lb.get_row_at_index(0)) is not None:
            lb.remove(r)
        rows = []
        lib_row = GroupRow(LIBRARY, "", "Library", "accessories-dictionary-symbolic")
        lib_row.count.set_text(str(len(lib.entries)))
        lb.append(lib_row)
        rows.append(lib_row)
        lb.append(_heading("STATIC GROUPS"))
        for g in lib.static:
            r = GroupRow(STATIC, g.name, g.name, "folder-symbolic")
            r.count.set_text(str(len(lib.in_static(g))))
            self._group_drop_target(r)
            lb.append(r)
            rows.append(r)
        if lib.smart:
            lb.append(_heading("SMART GROUPS"))
            for g in lib.smart:
                r = GroupRow(SMART, g.name, g.name, "folder-saved-search-symbolic")
                r.count.set_text(str(len(lib.in_smart(g))))
                r.set_tooltip_text(("All of: " if g.conjunction == 0 else "Any of: ") +
                                   "; ".join(c.describe() for c in g.conditions))
                lb.append(r)
                rows.append(r)
        kws = lib.all_keywords()
        if kws:
            lb.append(_heading("KEYWORDS"))
            for k, n in sorted(kws.items(), key=lambda kv: fold(kv[0]).lower()):
                r = GroupRow(KEYWORD, k, k, "tag-outline-symbolic")
                r.count.set_text(str(n))
                lb.append(r)
                rows.append(r)
        sel = next((r for r in rows if (r.kind, r.name) == cur), None) if keep else None
        self._selecting_group = True
        lb.select_row(sel or lib_row)
        self._selecting_group = False
        self.group = (sel or lib_row).kind, (sel or lib_row).name
        self._compute_members()

    def _group_drop_target(self, row: GroupRow):
        from .editing import group_drop_target
        group_drop_target(self, row)

    def on_group_selected(self, lb, row):
        if row is None or getattr(self, "_selecting_group", False):
            return
        self.group = (row.kind, row.name)
        self._compute_members()
        self.filter.changed(Gtk.FilterChange.DIFFERENT)
        self.update_count()

    def _compute_members(self):
        kind, name = self.group
        lib = self.lib
        if kind == STATIC:
            g = lib.static_group(name)
            self.group_members = {e.n for e in lib.in_static(g)} if g else set()
        elif kind == SMART:
            g = next((g for g in lib.smart if g.name == name), None)
            self.group_members = {e.n for e in lib.in_smart(g)} if g else set()
        elif kind == KEYWORD:
            low = name.lower()
            self.group_members = {e.n for e in lib.entries if low in (k.lower() for k in e.keywords)}
        else:
            self.group_members = None

    # ------------------------------------------------------------ entries
    def _add_column(self, title: str, get: Callable, key: Callable, expand: bool, width: int):
        fac = Gtk.SignalListItemFactory()

        def setup(f, li):
            lab = Gtk.Label(xalign=0, ellipsize=3, single_line_mode=True)
            if title == "Cite Key":
                lab.add_css_class("key-label")
            li.set_child(lab)

        def bind(f, li):
            e = li.get_item().entry
            text = get(e)
            if title == "Title" and e.files:
                text = text  # (a PDF column shows files)
            li.get_child().set_text(text)
            li.get_child().set_tooltip_text(text if title in ("Title", "Authors", "Journal") else None)
        fac.connect("setup", setup)
        fac.connect("bind", bind)
        col = Gtk.ColumnViewColumn(title=title, factory=fac, expand=expand, resizable=True)
        col.set_fixed_width(width)

        def cmp(a, b, *_):
            x, y = key(a.entry), key(b.entry)
            if title in ("Cite Key", "Year"):
                x, y = _natural(x), _natural(y)
            return (x > y) - (x < y)
        col.set_sorter(Gtk.CustomSorter.new(cmp))
        self.columns.append_column(col)
        if title == "Cite Key":  # the PDF column after the key
            self._add_pdf_column()
        return col

    def _add_pdf_column(self):
        fac = Gtk.SignalListItemFactory()
        fac.connect("setup", lambda f, li: li.set_child(Gtk.Image()))

        def bind(f, li):
            e = li.get_item().entry
            img = li.get_child()
            paths = e.file_paths()
            if not paths:
                img.set_from_icon_name(None)
                img.set_tooltip_text(None)
            elif all(os.path.exists(p) for p in paths):
                img.set_from_icon_name("x-office-document-symbolic")
                img.set_tooltip_text("\n".join(os.path.basename(p) for p in paths))
            else:
                img.set_from_icon_name("dialog-warning-symbolic")
                img.set_tooltip_text("Linked file missing on this computer")
        fac.connect("bind", bind)
        col = Gtk.ColumnViewColumn(title="", factory=fac, resizable=False)
        col.set_fixed_width(28)

        def cmp(a, b, *_):
            x, y = len(a.entry.files), len(b.entry.files)
            return (x > y) - (x < y)
        col.set_sorter(Gtk.CustomSorter.new(cmp))
        self.columns.append_column(col)

    def fill_entries(self, select_keys: Optional[List[str]] = None):
        rows = [Row(e) for e in self.lib.entries]
        self.store.splice(0, self.store.get_n_items(), rows)
        self.filter.changed(Gtk.FilterChange.DIFFERENT)
        self.update_count()
        if select_keys:
            self.select_keys(select_keys)
        else:
            self.details.show([])

    def select_keys(self, keys: List[str], scroll: bool = True):
        want = {k.lower() for k in keys}
        self.selection.unselect_all()
        first = None
        for i in range(self.sorted.get_n_items()):
            if self.sorted.get_item(i).entry.key.lower() in want:
                self.selection.select_item(i, False)
                if first is None:
                    first = i
        if first is not None and scroll:
            self.columns.scroll_to(first, None, Gtk.ListScrollFlags.NONE, None)
        self.on_selection()

    def selected(self) -> List[Entry]:
        out = []
        bits = self.selection.get_selection()
        ok, it, pos = Gtk.BitsetIter.init_first(bits)
        while ok:
            out.append(self.sorted.get_item(pos).entry)
            ok, pos = it.next()
        return out

    def selected_keys(self) -> List[str]:
        return [e.key for e in self.selected()]

    def on_selection(self):
        self.details.show(self.selected())

    def on_activate(self, pos: int):
        e = self.sorted.get_item(pos).entry
        paths = [p for p in e.file_paths() if os.path.exists(p)]
        if paths:
            self.open_path(paths[0])
        elif e.urls:
            self.open_uri(e.urls[0])

    def open_path(self, path: str):
        Gtk.FileLauncher(file=Gio.File.new_for_path(path)).launch(self, None, None)

    def open_uri(self, uri: str):
        Gtk.UriLauncher(uri=uri).launch(self, None, None)

    def on_search(self, entry):
        self.search_terms = fold(entry.get_text()).lower().split()
        self.filter.changed(Gtk.FilterChange.DIFFERENT)
        self.update_count()

    def _match(self, row: Row) -> bool:
        e = row.entry
        if self.group_members is not None and e.n not in self.group_members:
            return False
        if self.search_terms:
            t = e.search_text()
            return all(term in t for term in self.search_terms)
        return True

    def update_count(self):
        n = self.filtered.get_n_items()
        total = len(self.lib.entries) if self.lib else 0
        kind, name = self.group
        where = "Library" if kind == LIBRARY else name
        self.count.set_text(f"{n} of {total} entries — {where}" if n != total else f"{total} entries")

    # ------------------------------------------------------------ closing
    def on_close(self, *a):
        if self.details.dirty():
            d = Adw.AlertDialog(heading="Save the edited entry?",
                                body="The entry being edited has changes that are not saved.")
            d.add_response("cancel", "Cancel")
            d.add_response("discard", "Discard")
            d.add_response("save", "Save")
            d.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
            d.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)

            def resp(dlg, r):
                if r == "save" and not self.details.save():
                    return
                if r in ("save", "discard"):
                    self.details.discard()
                    self.close()
            d.connect("response", resp)
            d.present(self)
            return True
        self.settings["window"] = {"width": self.get_width(), "height": self.get_height(),
                                   "maximized": self.is_maximized(), "paned": self.paned.get_position()}
        self.settings.save()
        if self._watch:
            GLib.source_remove(self._watch)
            self._watch = 0
        return False

    # ------------------------------------------------------------ testing
    def _screenshot(self):
        path = self.app.screenshot
        w, h = self.get_width(), self.get_height()
        paintable = Gtk.WidgetPaintable(widget=self)
        snap = Gtk.Snapshot()
        paintable.snapshot(snap, w, h)
        node = snap.to_node()
        if node is not None:
            tex = self.get_renderer().render_texture(node, None)
            tex.save_to_png(path)
        self.app.quit()
        return False
