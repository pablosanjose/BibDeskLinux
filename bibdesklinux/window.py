"""The main window: groups | entries | details."""
from __future__ import annotations

import os
from typing import Callable, List, Optional

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from .library import Entry, Library, LibraryError
from .tex import fold

LIBRARY, STATIC, SMART, KEYWORD = "library", "static", "smart", "keyword"


class GroupRow(Gtk.ListBoxRow):
    def __init__(self, kind: str, name: str, label: str, icon: str):
        super().__init__()
        self.kind, self.name = kind, name
        compact = kind != LIBRARY  # the groups of a section: smaller rows
        m = 1 if compact else 4
        box = Gtk.Box(spacing=8 if not compact else 6, margin_start=6, margin_end=6, margin_top=m, margin_bottom=m)
        if compact:
            self.add_css_class("group-item")
        # the first icon the theme has (GNOME 49's has no tag icon)
        box.append(Gtk.Image.new_from_gicon(Gio.ThemedIcon.new_from_names(icon.split("|"))))
        self.label = Gtk.Label(label=label, xalign=0, hexpand=True, ellipsize=3)
        box.append(self.label)
        self.count = Gtk.Label(xalign=1)
        self.count.add_css_class("count")
        box.append(self.count)
        self.set_child(box)


class SectionRow(Gtk.ListBoxRow):
    """A section heading of the sidebar; activating it folds or unfolds the section."""

    def __init__(self, section: str, text: str, n: int, folded: bool):
        super().__init__(selectable=False, activatable=True)
        self.section = section
        self.add_css_class("sidebar-section")
        box = Gtk.Box(spacing=4, margin_start=4, margin_end=6)
        self.arrow = Gtk.Image()
        self.arrow.add_css_class("dim-label")
        box.append(self.arrow)
        box.append(Gtk.Label(label=text, xalign=0, hexpand=True, css_classes=["sidebar-heading"]))
        self.count = Gtk.Label(label=str(n), xalign=1, css_classes=["count"])
        box.append(self.count)
        self.set_child(box)
        self.set_folded(folded)

    def set_folded(self, folded: bool):
        self.folded = folded
        self.arrow.set_from_icon_name("pan-end-symbolic" if folded else "pan-down-symbolic")
        self.count.set_visible(folded)
        self.set_tooltip_text("Show the groups" if folded else "Hide the groups")


def _natural(s: str):
    import re
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", fold(s).lower())]


FILES = "Files"  # the column of linked-file icons
COLUMNS = [
    # title, getter, sort key, expand, width, shown by default
    ("Cite Key", lambda e: e.key, lambda e: e.key.lower(), False, 170, True),
    (FILES, None, None, False, 28, True),
    ("Type", lambda e: e.type, lambda e: e.type, False, 90, False),
    ("Authors", lambda e: e.authors_short(2), lambda e: fold(e.people[0].last if e.people else "").lower(),
     False, 170, True),
    ("First Author", lambda e: e.people[0].initials() if e.people else "",
     lambda e: fold(e.people[0].full_last if e.people else "").lower(), False, 130, False),
    ("Second Author", lambda e: e.people[1].initials() if len(e.people) > 1 else "",
     lambda e: fold(e.people[1].full_last if len(e.people) > 1 else "").lower(), False, 130, False),
    ("Last Author", lambda e: e.people[-1].initials() if len(e.people) > 1 else "",
     lambda e: fold(e.people[-1].full_last if len(e.people) > 1 else "").lower(), False, 130, False),
    ("Year", lambda e: e.year, lambda e: e.year, False, 50, True),
    ("Title", lambda e: e.title, lambda e: fold(e.title).lower(), True, 300, True),
    ("Journal", lambda e: e.container, lambda e: fold(e.container).lower(), False, 140, True),
    ("Volume", lambda e: e.value("volume"), lambda e: e.value("volume"), False, 60, False),
    ("Pages", lambda e: e.value("pages"), lambda e: e.value("pages"), False, 80, False),
    ("Keywords", lambda e: ", ".join(e.keywords), lambda e: fold(", ".join(e.keywords)).lower(), False, 140, False),
    ("Added", lambda e: e.date_added[:10], lambda e: e.date_added, False, 90, True),
    ("Modified", lambda e: e.date_modified[:10], lambda e: e.date_modified, False, 90, False),
]
NATURAL = {"Cite Key", "Year", "Volume", "Pages"}  # sorted with numbers as numbers


class Row(GObject.Object):
    """An entry in the list models."""
    __gtype_name__ = "BDLRow"

    def __init__(self, entry: Entry):
        super().__init__()
        self.entry = entry


class Window(Adw.ApplicationWindow):
    def __init__(self, app, path: Optional[str], lib: Optional[Library] = None):
        super().__init__(application=app)
        self.app = app
        self.settings = app.settings
        self.lib: Optional[Library] = None
        self.doc = None  # scripting.Document: the library as other programs see it
        self._shown: List[Entry] = []  # the entries in the list (pending changes applied)
        self._doc_refresh = 0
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
        self._unreadable: Optional[str] = None  # why the library's file can't be read now (deleted, damaged)
        tv.add_top_bar(self.banner)
        tv.add_top_bar(self._pending_bar())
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
        sec.append("New Entries from Clipboard", "win.add-from-clipboard")
        sec.append("New Static Group…", "win.new-group")
        sec.append("New Smart Group…", "win.new-smart-group")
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
        self.details_toggle = Gtk.ToggleButton(icon_name="sidebar-show-right-symbolic",
                                               tooltip_text="Show Linked Files and Record (Shift+F9)",
                                               active=bool(self.settings["show_details"]))
        self.details_toggle.connect("notify::active", lambda b, *_: self.show_details(b.get_active()))
        self.header.pack_end(self.details_toggle)

        # sidebar
        self.groups = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.groups.add_css_class("navigation-sidebar")
        self.groups.add_css_class("groups-pane")
        self.groups.connect("row-selected", self.on_group_selected)
        self.groups.connect("row-activated", self.on_group_activated)
        sw = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=self.groups, vexpand=True)
        # under the groups, as in BibDesk: a + button to make a static or a smart group
        gmenu = Gio.Menu()
        gmenu.append("New Static Group…", "win.new-group")
        gmenu.append("New Smart Group…", "win.new-smart-group")
        self.new_group_button = Gtk.MenuButton(icon_name="list-add-symbolic", menu_model=gmenu,
                                               tooltip_text="New Group", direction=Gtk.ArrowType.UP)
        self.new_group_button.add_css_class("flat")
        gbar = Gtk.Box(margin_start=6, margin_end=6, margin_top=3, margin_bottom=3)
        gbar.append(self.new_group_button)
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        side.append(sw)
        side.append(Gtk.Separator())
        side.append(gbar)
        self.split.set_sidebar(side)

        # entries
        self.store = Gio.ListStore(item_type=Row)
        self.filter = Gtk.CustomFilter.new(self._match)
        self.filtered = Gtk.FilterListModel(model=self.store, filter=self.filter)
        self.columns = Gtk.ColumnView(show_column_separators=False, show_row_separators=False,
                                      reorderable=True)
        self.columns.add_css_class("data-table")
        # The store holds the rows in the order shown: sorting is done here, in Python, from
        # each column's places worked out once (GTK's sorters call Python per comparison).
        self.sorted = self.filtered
        self._quiet = False
        self.selection = Gtk.MultiSelection(model=self.sorted)
        self.selection.connect("selection-changed", lambda *_: self.on_selection())
        self.columns.set_model(self.selection)
        self.columns.connect("activate", lambda cv, pos: self.on_activate(pos))
        # Delete and Ctrl+Backspace delete the selected entries, from the list only (in a
        # text field they edit the text); Ctrl+Delete does it from anywhere
        keys = Gtk.ShortcutController(scope=Gtk.ShortcutScope.LOCAL)
        keys.add_shortcut(Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string("Delete|KP_Delete|<Control>BackSpace"),
                                       action=Gtk.NamedAction.new("win.delete")))
        self.columns.add_controller(keys)
        self._cols = {}
        self._rank_cache: dict = {}
        self._live_cells, self._striping, self._stripe_after_paint = set(), False, False
        self.filtered.connect("items-changed", self._restripe)
        self.columns.connect("realize", lambda w: w.get_frame_clock().connect("after-paint", self._on_after_paint))
        self.column_menu = Gio.Menu()
        shown = self.settings["columns"]
        # the columns in the order, and at the widths, they were left in
        order = [t for t in self.settings["column_order"] if any(c[0] == t for c in COLUMNS)]
        widths = self.settings["column_widths"]
        for title, get, key, expand, width, default in sorted(
                COLUMNS, key=lambda c: order.index(c[0]) if c[0] in order else len(order)):
            if title != FILES and isinstance(widths.get(title), int) and widths[title] > 0:
                width = widths[title]
            col = self._add_pdf_column() if title == FILES else self._add_column(title, get, key, expand, width)
            col.set_visible(bool(shown.get(title, default)))
            col.set_header_menu(self.column_menu)  # right-click on a header: the columns to show
            col.connect("notify::fixed-width", self._columns_moved)
            self._cols[title] = col
        self._columns_save = 0
        self.columns.get_columns().connect("items-changed", self._columns_moved)
        self.columns.get_sorter().connect("changed", lambda *_: self._apply_sort())
        self.columns.sort_by_column(self._cols["Added"], Gtk.SortType.DESCENDING)
        lsw = Gtk.ScrolledWindow(child=self.columns, vexpand=True, hexpand=True)
        self.list_scroll = lsw

        from .details import Details
        self.details = Details(self)
        self.details.add_css_class("details-pane")
        self.paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL, start_child=lsw, end_child=self.details,
                               resize_start_child=True, resize_end_child=False, shrink_end_child=False)
        self.paned.set_position(w.get("paned", 760))
        self._paned_pos = w.get("paned", 760)  # where the divider goes when the pane comes back
        self.details.set_visible(bool(self.settings["show_details"]))
        self.split.set_content(self.paned)

        self.count = Gtk.Label(xalign=0, margin_start=12, margin_top=4, margin_bottom=4)
        self.count.add_css_class("count")
        bottom = Gtk.Box()
        bottom.append(self.count)
        bottom.append(Gtk.Box(hexpand=True))
        # which file is open (the header shows the search, not the title)
        self.file_label = Gtk.Label(ellipsize=1, max_width_chars=60)
        self.file_button = Gtk.Button(child=self.file_label, action_name="win.show-library",
                                      margin_end=6, valign=Gtk.Align.CENTER)
        self.file_button.add_css_class("flat")
        self.file_button.add_css_class("count")
        bottom.append(self.file_button)
        tv.add_bottom_bar(bottom)

        self._actions()
        self.apply_appearance()
        self.connect("close-request", self.on_close)
        self.stack.set_visible_child_name("empty")
        self.update_recent()
        if path or lib is not None:
            self.open_library(path, lib)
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
            "toggle-details": (lambda *_: self.details_toggle.set_active(not self.details_toggle.get_active()),
                               "<Shift>F9"),
            "undo": (self.on_undo, None),
            "open-linked": (self.open_linked, "<Ctrl><Shift>o"),
        }
        for name, (cb, accel) in acts.items():
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", lambda act, p, cb=cb: cb())
            self.add_action(a)
            if accel:
                self.app.set_accels_for_action(f"win.{name}", [accel])
        self._column_actions()
        a = Gio.SimpleAction.new("open-recent", GLib.VariantType.new("s"))
        a.connect("activate", lambda act, p: self.open_library(p.get_string()))
        self.add_action(a)
        # editing actions live in editing.py
        from .editing import install_actions
        install_actions(self)

    def apply_appearance(self):
        """Preferences › Appearance (the fonts are the app's CSS: see app.apply_appearance)."""
        if self.settings["count_badges"]:
            self.groups.add_css_class("badges")
        else:
            self.groups.remove_css_class("badges")

    def show_details(self, show: bool):
        """Show or hide the side pane (linked files and record); the list takes its room."""
        if self.details.get_visible() == show:
            return
        if not show:
            self._paned_pos = self.paned.get_position()
        self.details.set_visible(show)
        if show:
            self.paned.set_position(self._paned_pos)
        if self.details_toggle.get_active() != show:
            self.details_toggle.set_active(show)
        self.settings["show_details"] = show
        self.settings.save()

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

    def open_library(self, path: Optional[str], lib: Optional[Library] = None):
        if self.doc is not None and self.doc.modified():
            self.toast("Save or discard the changes made by another program first")
            return
        if lib is None:
            try:
                lib = Library(path, self.settings)
            except LibraryError as e:
                self.error("The library could not be opened", str(e))
                return
        old = self.lib.path if self.lib else None
        self.lib = lib
        self._unreadable = None
        from .scripting import Document
        self.doc = Document(lib, self._doc_changed)
        self.settings.add_recent(lib.path)
        if not getattr(self.app, "session_started", False):  # this run's session: what is open now
            self.app.session_started = True
            self.settings["session"] = []
        session = [p for p in self.settings["session"] if p != old and p != lib.path]
        self.settings["session"] = session + [lib.path]
        self.settings.save()
        self.update_recent()
        self.set_title(f"{lib.name} — BibDesk Linux")
        folder = lib.dir.replace(os.path.expanduser("~"), "~", 1)
        self.file_label.set_text(f"{lib.name}  —  {folder}")
        self.file_button.set_tooltip_text(f"{lib.path}\nClick to show it in Files")
        self.stack.set_visible_child_name("library")
        self.fill_groups()
        self.fill_entries()
        self.update_banner()
        self._warm_up()
        if self._watch:
            GLib.source_remove(self._watch)
        self._watch = GLib.timeout_add_seconds(2, self._check_disk)
        dup = lib.duplicate_keys()
        if dup:
            self.toast(f"{len(dup)} cite keys are used twice: {', '.join(dup[:3])}…")

    def _warm_up(self):
        """After the window is shown, in idle moments: each entry's search text and the
        places for the columns shown, so the first search and sorts are quick."""
        self._warm_gen = gen = getattr(self, "_warm_gen", 0) + 1
        lib = self.lib
        work = iter([lambda e=e: e.search_text() for e in self._shown] +
                    [lambda i=i: self._ranks(i) for i, c in enumerate(COLUMNS) if self._cols[c[0]].get_visible()])

        def step():
            if self._warm_gen != gen or self.lib is not lib:
                return False  # another library, or a reload: its own warm-up
            for _ in range(200):
                f = next(work, None)
                if f is None:
                    return False
                f()
            return True
        GLib.idle_add(step, priority=GLib.PRIORITY_LOW)

    def _check_disk(self):
        """Every 2 s: reload when the file changed (Syncthing replaces it by a rename).
        Never lets an error end the watch."""
        try:
            if self.lib and self.lib.changed_on_disk():
                self.reload()
            elif self._unreadable:  # the file is back, as it was
                self._unreadable = None
                self.update_banner()
        except Exception:
            import traceback
            traceback.print_exc()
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
        try:
            self.lib.reload()
        except LibraryError as e:
            # in the banner, not a dialog: the watch tries again every 2 s, and its
            # dialogs would pile up over the window, which then can't be closed
            self._unreadable = str(e)
            self.update_banner()
            if force:
                self.error("The library could not be reloaded", str(e))
            return
        self._unreadable = None
        self.refresh()  # selection (by id), scroll position and group kept
        self.toast("The library changed on disk and was reloaded" if not force else "Reloaded")

    def refresh(self, select_keys: Optional[List[str]] = None, keep_scroll: bool = True):
        """Rebuild the views after the library changed: select_keys selected (and
        scrolled to), else the selection (by id) and the scroll position kept."""
        ids = [e.id for e in self.selected()] if select_keys is None else None
        adj = self.list_scroll.get_vadjustment()
        top = adj.get_value()
        self.fill_groups(keep=True)
        self.fill_entries(select_keys, ids=ids)
        if select_keys is None and keep_scroll:
            self._keep_scroll(adj, top)
        self.update_banner()
        self._warm_up()

    def refresh_groups(self):
        """After a change to static groups only (entries added to or removed from one):
        the list keeps its rows, which get the new library's entries, so the selection,
        the scroll position and the rows under the pointer stay as they are. Rebuilding the
        list in the middle of a drag onto a group moved the selection to the first row.
        If an entry did change after all, a full refresh."""
        new = self.doc.entries() if self.doc is not None else list(self.lib.entries)
        by_id = {e.id: e for e in new}
        rows = [self.store.get_item(i) for i in range(self.store.get_n_items())]

        def same(e) -> bool:
            n = by_id.get(e.id)
            return n is not None and (n.key, n.type, n.pending, [(f.name, f.raw) for f in n.fields]) == \
                (e.key, e.type, e.pending, [(f.name, f.raw) for f in e.fields])
        if len(rows) != len(new) or not all(same(r.entry) for r in rows):
            self.refresh()
            return
        members = {r.entry.id for r in rows if self.group_members is None or r.entry.n in self.group_members}
        for r in rows:
            r.entry = by_id[r.entry.id]
        self._shown = new
        self._rank_cache = {}  # entry numbers may have moved (a new group block in the file)
        self.fill_groups(keep=True)  # (and the group's members, by the new entry numbers)
        if members != {e.id for e in self._shown if self.group_members is None or e.n in self.group_members}:
            self.filter.changed(Gtk.FilterChange.DIFFERENT)  # the group shown gained or lost entries
            self.update_count()
        self.details.entries = [by_id.get(e.id, e) for e in self.details.entries]
        self.mark_groups(self.selected())
        self.update_banner()

    def _keep_scroll(self, adj: Gtk.Adjustment, top: float):
        """Scroll back to top while the list measures its new rows (GTK sets the height
        in steps, after the next frames), for half a second."""
        def put(*_):
            adj.set_value(min(top, max(0.0, adj.get_upper() - adj.get_page_size())))
        put()
        hid = adj.connect("changed", put)

        def stop():
            adj.disconnect(hid)
            put()
            return False
        GLib.timeout_add(500, stop)

    # ------------------------------------------------------------ changes made by other programs
    def _doc_changed(self):
        """The document's view changed (a script's call, a reload, a save): the list
        and the bar follow, once per burst of calls."""
        if not self._doc_refresh:
            self._doc_refresh = GLib.idle_add(self._refresh_from_doc)

    def _refresh_from_doc(self):
        self._doc_refresh = 0
        if self.lib is not None:
            self.refresh()
        return False

    def _pending_bar(self) -> Gtk.Widget:
        box = Gtk.Box(spacing=8, css_classes=["pending-bar"])
        box.append(Gtk.Label(label="Changes made by another program are not saved yet", xalign=0, hexpand=True,
                             wrap=True))
        discard = Gtk.Button(label="Discard")
        discard.connect("clicked", lambda *_: self.discard_pending())
        save = Gtk.Button(label="Save", css_classes=["suggested-action"])
        save.connect("clicked", lambda *_: self.save_pending())
        box.append(discard)
        box.append(save)
        self.pending_revealer = Gtk.Revealer(child=box, reveal_child=False)
        return self.pending_revealer

    def save_pending(self) -> bool:
        from .scripting import ScriptError
        try:
            self.doc.save()
        except ScriptError as e:
            self.error("Not saved", f"{e}\n\nThe changes were discarded.")
            return False
        self.toast("Saved the changes made by another program")
        return True

    def discard_pending(self):
        self.doc.revert()
        self.toast("Discarded the changes made by another program")

    def refuse_pending(self, entries) -> bool:
        """True (and says so) if one of the entries has changes made by another program
        that are not saved: the app's own editing leaves it alone until then."""
        if any(getattr(e, "pending", False) for e in entries):
            self.toast("This entry has changes made by another program that are not saved yet: "
                       "save or discard them first")
            return True
        return False

    def show_ids(self, ids: List[str]):
        """Scripting's Show: select the entries (clearing the search and showing the whole
        library if they are hidden), scroll to the first, and bring the window up."""
        shown = {self.sorted.get_item(i).entry.id for i in range(self.sorted.get_n_items())}
        if any(i not in shown for i in ids):
            self.search.set_text("")
            self.search_terms = []
            self.groups.select_row(self.groups.get_row_at_index(0))
            self.group = (LIBRARY, "")
            self._compute_members()
            self.filter.changed(Gtk.FilterChange.DIFFERENT)
            self.update_count()
        self.select_ids(ids)
        self.present()

    def update_banner(self):
        self.pending_revealer.set_reveal_child(bool(self.doc is not None and self.doc.modified()))
        why = None
        if self.lib:
            why = self.lib.blocked() if self.settings.get("check_syncthing", True) else None
        if self._unreadable:
            self.banner.set_title(f"{self._unreadable}. The entries shown are the last ones read.")
            self.banner.set_revealed(True)
        elif why:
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
        folded = set(self.settings["folded_sections"])

        def section(kind: str, text: str, n: int):
            lb.append(SectionRow(kind, text, n, kind in folded))

        def add(r: GroupRow):
            r.set_visible(r.kind not in folded)
            lb.append(r)
            rows.append(r)
        section(STATIC, "STATIC GROUPS", len(lib.static))
        for g in lib.static:
            r = GroupRow(STATIC, g.name, g.name, "folder-symbolic")
            r.count.set_text(str(len(lib.in_static(g))))
            self._group_drop_target(r)
            add(r)
        if lib.smart:
            section(SMART, "SMART GROUPS", len(lib.smart))
            for g in lib.smart:
                r = GroupRow(SMART, g.name, g.name, "folder-saved-search-symbolic")
                r.count.set_text(str(len(lib.in_smart(g))))
                r.set_tooltip_text(("All of: " if g.conjunction == 0 else "Any of: ") +
                                   "; ".join(c.describe() for c in g.conditions))
                add(r)
        kws = lib.all_keywords()
        if kws:
            section(KEYWORD, "KEYWORDS", len(kws))
            for k, n in sorted(kws.items(), key=lambda kv: fold(kv[0]).lower()):
                r = GroupRow(KEYWORD, k, k, "tag-outline-symbolic|user-bookmarks-symbolic")
                r.count.set_text(str(n))
                add(r)
        sel = next((r for r in rows if (r.kind, r.name) == cur), None) if keep else None
        self._selecting_group = True
        lb.select_row(sel or lib_row)
        self._selecting_group = False
        self.group = (sel or lib_row).kind, (sel or lib_row).name
        self._compute_members()

    def _group_drop_target(self, row: GroupRow):
        from .editing import group_drop_target
        group_drop_target(self, row)

    def on_group_activated(self, lb, row):
        if isinstance(row, SectionRow):
            self.fold_section(row.section, not row.folded)

    def fold_section(self, section: str, folded: bool):
        """Fold or unfold a sidebar section (the selected group stays selected, if hidden)."""
        i = 0
        while (r := self.groups.get_row_at_index(i)) is not None:
            if isinstance(r, SectionRow) and r.section == section:
                r.set_folded(folded)
            elif isinstance(r, GroupRow) and r.kind == section:
                r.set_visible(not folded)
            i += 1
        rest = [s for s in self.settings["folded_sections"] if s != section]
        self.settings["folded_sections"] = rest + [section] if folded else rest
        self.settings.save()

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
            li.get_child().set_text(text)
            li.get_child().set_tooltip_text(text if title in ("Title", "Authors", "Journal", "Keywords") else None)
        fac.connect("setup", setup)
        fac.connect("bind", bind)
        self._stripes(fac)
        col = Gtk.ColumnViewColumn(title=title, factory=fac, expand=expand, resizable=True)
        col.set_fixed_width(width)

        col.set_sorter(self._rank_sorter(title))
        self.columns.append_column(col)
        return col

    @staticmethod
    def _rank_sorter(title: str) -> Gtk.Sorter:
        # never asked to compare (see _apply_sort): it makes the header clickable
        return Gtk.CustomSorter.new(None)

    def _ordered(self, rows: list) -> list:
        """rows in the order of the sorted column (stable: ties keep their order)."""
        sorter = self.columns.get_sorter()
        col = sorter.get_primary_sort_column()
        if col is None or self.lib is None:
            return rows
        title = next(t for t, c in self._cols.items() if c == col)
        ranks = self._ranks(next(i for i, c in enumerate(COLUMNS) if c[0] == title))
        return sorted(rows, key=lambda r: ranks.get(r.entry.n, 0),
                      reverse=sorter.get_primary_sort_order() == Gtk.SortType.DESCENDING)

    def _apply_sort(self):
        if self.lib is None or not self.store.get_n_items():
            return
        keys = self.selected_keys()
        rows = [self.store.get_item(i) for i in range(self.store.get_n_items())]
        self._quiet = True  # same selection: the side pane is left as it is
        try:
            self.store.splice(0, len(rows), self._ordered(rows))
            self.select_keys(keys, scroll=bool(keys))
        finally:
            self._quiet = False

    def _ranks(self, i: int) -> dict:
        """Entry number -> its place when sorted by column i (equal keys, equal places);
        worked out once per column and library state."""
        got = self._rank_cache.get(i)
        if got is None:
            title, key = COLUMNS[i][0], COLUMNS[i][2]
            if title == FILES:
                def k(e):
                    return len(e.files)
            elif title in NATURAL:
                def k(e):
                    return _natural(key(e))
            else:
                k = key
            keyed = sorted(((k(e), e.n) for e in self._shown), key=lambda t: t[0])
            got, rank, last = {}, 0, object()
            for kv, n in keyed:
                if kv != last:
                    rank, last = rank + 1, kv
                got[n] = rank
            self._rank_cache[i] = got
        return got

    def _stripes(self, fac: Gtk.SignalListItemFactory):
        """Alternate rows get the class "odd" (a faint stripe, as in BibDesk), from the
        item's position: GTK reuses row widgets, so CSS :nth-child would move the stripes."""
        fac.connect("setup", lambda f, li: (self._live_cells.add(li),
                                            li.connect("notify::position", lambda *_: self._restripe())))
        fac.connect("teardown", lambda f, li: self._live_cells.discard(li))
        fac.connect("bind", lambda f, li: self._restripe())

    def _restripe(self, *_):
        # Not inside bind: GTK may not have put the row widget in the list yet, and a
        # Python wrapper of it then would free it. Done once before the next frame, and
        # once after it (the list view moves rows during layout without notifying).
        self._stripe_after_paint = True
        if not self._striping:
            self._striping = True
            GLib.idle_add(self._mark_stripes, priority=GLib.PRIORITY_HIGH_IDLE)

    def _on_after_paint(self, *_):
        if self._stripe_after_paint:
            self._stripe_after_paint = False
            self._mark_stripes()

    def _mark_stripes(self):
        self._striping = False
        for li in list(self._live_cells):
            pos = li.get_position()
            child = li.get_child()
            if child is None or li.get_item() is None or pos == Gtk.INVALID_LIST_POSITION:
                continue
            cell = child.get_parent()
            row = cell.get_parent() if cell is not None else None
            if row is None:
                continue
            if pos % 2:
                row.add_css_class("odd")
            else:
                row.remove_css_class("odd")
        return False

    def _add_pdf_column(self):
        fac = Gtk.SignalListItemFactory()

        def setup(f, li):
            img = Gtk.Image(halign=Gtk.Align.CENTER, css_classes=["file-icon"])
            click = Gtk.GestureClick(button=Gdk.BUTTON_PRIMARY)
            click.connect("pressed", self._file_icon_pressed, li)
            img.add_controller(click)
            li.set_child(img)
        fac.connect("setup", setup)

        def bind(f, li):
            e = li.get_item().entry
            img = li.get_child()
            paths = e.file_paths()
            if not paths:
                img.set_from_icon_name(None)
                img.set_tooltip_text(None)
            elif all(os.path.exists(p) for p in paths):
                img.set_from_icon_name("x-office-document-symbolic")
                img.set_tooltip_text("Double-click to open " + ("it" if len(paths) == 1 else f"all {len(paths)}")
                                     + ":\n"
                                     + "\n".join(os.path.basename(p) for p in paths))
            else:
                img.set_from_icon_name("dialog-warning-symbolic")
                img.set_tooltip_text("Linked file missing on this computer")
        fac.connect("bind", bind)
        self._stripes(fac)
        col = Gtk.ColumnViewColumn(title="", factory=fac, resizable=False)
        col.set_fixed_width(28)

        col.set_sorter(self._rank_sorter(FILES))
        self.columns.append_column(col)
        return col

    def _file_icon_pressed(self, click, n, x, y, li):
        """A double-click on a row's file icon opens all its linked files, instead of the
        record (a double-click anywhere else in the row); a single click only selects."""
        if n != 2:
            return
        row = li.get_item()
        if row is None or not row.entry.files:
            return  # no file: the row's double-click, which edits
        click.set_state(Gtk.EventSequenceState.CLAIMED)  # the row doesn't see this click
        self._icon_opened = GLib.get_monotonic_time()
        paths = [p for p in row.entry.file_paths() if os.path.exists(p)]
        if not paths:
            self.toast("The linked file is missing on this computer")
        for p in paths:
            self.open_path(p)

    def _column_actions(self):
        """One checkbox per column in the headers' context menu (as BibDesk's)."""
        for title, *_ in COLUMNS:
            col = self._cols[title]
            name = "column-" + title.lower().replace(" ", "-")
            a = Gio.SimpleAction.new_stateful(name, None, GLib.Variant.new_boolean(col.get_visible()))
            a.connect("change-state", self.on_column_toggled, title)
            self.add_action(a)
            self.column_menu.append("Linked Files" if title == FILES else title, f"win.{name}")

    def _columns_moved(self, *_):
        """A column dragged to another place or resized: remembered (once the drag ends)."""
        if self._columns_save:
            GLib.source_remove(self._columns_save)
        self._columns_save = GLib.timeout_add(500, self._save_columns)

    def _save_columns(self):
        self._columns_save = 0
        cols = self.columns.get_columns()
        title_of = {c: t for t, c in self._cols.items()}
        order = [title_of[cols.get_item(i)] for i in range(cols.get_n_items()) if cols.get_item(i) in title_of]
        self.settings["column_order"] = order
        self.settings["column_widths"] = {t: c.get_fixed_width() for t, c in self._cols.items()
                                          if t != FILES and c.get_fixed_width() > 0}
        self.settings.save()
        return False

    def on_column_toggled(self, action, value, title):
        show = value.get_boolean()
        if not show and sum(c.get_visible() for c in self._cols.values()) <= 1:
            return  # keep one column
        action.set_state(value)
        self._cols[title].set_visible(show)
        self.settings["columns"] = {t: c.get_visible() for t, c in self._cols.items()}
        self.settings.save()

    def fill_entries(self, select_keys: Optional[List[str]] = None, ids: Optional[List[str]] = None):
        self._rank_cache = {}  # a new library state: places worked out again when asked
        self._shown = self.doc.entries() if self.doc is not None else list(self.lib.entries)
        rows = self._ordered([Row(e) for e in self._shown])
        self.store.splice(0, self.store.get_n_items(), rows)
        self.filter.changed(Gtk.FilterChange.DIFFERENT)
        self.update_count()
        if select_keys:
            self.select_keys(select_keys)
        elif ids:
            self.select_ids(ids, scroll=False)
        else:
            self.details.show([])

    def select_ids(self, ids: List[str], scroll: bool = True):
        want = set(ids)
        self.selection.unselect_all()
        first = None
        for i in range(self.sorted.get_n_items()):
            if self.sorted.get_item(i).entry.id in want:
                self.selection.select_item(i, False)
                if first is None:
                    first = i
        if first is not None and scroll:
            self.columns.scroll_to(first, None, Gtk.ListScrollFlags.NONE, None)
        self.on_selection()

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
        if not self._quiet:
            sel = self.selected()
            self.details.show(sel)
            self.mark_groups(sel)

    def mark_groups(self, entries: List[Entry]):
        """The static groups that hold one of the entries are highlighted, as in BibDesk."""
        keys = {e.key.lower() for e in entries}
        i = 0
        while (r := self.groups.get_row_at_index(i)) is not None:
            i += 1
            if isinstance(r, GroupRow) and r.kind == STATIC:
                g = self.lib.static_group(r.name) if keys and self.lib else None
                if g is not None and any(k.lower() in keys for k in g.keys):
                    r.add_css_class("holds-selection")
                else:
                    r.remove_css_class("holds-selection")

    def on_activate(self, pos: int):
        """Double-click or Enter: edit the entry in the side pane, as BibDesk does."""
        if GLib.get_monotonic_time() - getattr(self, "_icon_opened", 0) < 500_000:
            return  # the double-click was on the file icon: it opened the files
        e = self.sorted.get_item(pos).entry
        if self.refuse_pending([e]):
            return
        if self.details.dirty():
            if getattr(self.details.editor.entry, "key", None) != e.key:
                self.toast("Save or cancel the entry being edited first")
            return
        self.select_keys([e.key], scroll=False)
        self.details.edit(e)

    def open_linked(self):
        """Open the selected entry's first linked file (or, without one, its first web link)."""
        e = self.details.current()
        if e is None:
            return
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
        total = len(self._shown) if self.lib else 0
        kind, name = self.group
        where = "Library" if kind == LIBRARY else name
        self.count.set_text(f"{n} of {total} entries — {where}" if n != total else f"{total} entries")

    # ------------------------------------------------------------ closing
    def on_close(self, *a):
        if self.doc is not None and self.doc.modified():
            d = Adw.AlertDialog(heading="Save the changes made by another program?",
                                body="A program (a script) changed this library through BibDesk Linux, and its "
                                     "changes are not saved yet.")
            d.add_response("cancel", "Cancel")
            d.add_response("discard", "Discard")
            d.add_response("save", "Save")
            d.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
            d.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)

            def resp_pending(dlg, r):
                if r == "save" and not self.save_pending():
                    return
                if r in ("save", "discard"):
                    if self.doc.modified():
                        self.doc.revert()
                    self.close()
            d.connect("response", resp_pending)
            d.present(self)
            return True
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
                                   "maximized": self.is_maximized(),
                                   "paned": self.paned.get_position() if self.details.get_visible() else self._paned_pos}
        others = [w for w in self.app.get_windows() if w is not self and getattr(w, "lib", None)]
        if self.lib and others:  # the last window's library stays: closing it quits the app
            self.settings["session"] = [p for p in self.settings["session"] if p != self.lib.path]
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
