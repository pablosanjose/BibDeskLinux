"""Drive the real app on a scratch library and check what it writes.

    python3 tools/gui_check.py SCRATCH_DIR

SCRATCH_DIR must hold biblio.bib (a copy!) and a Bibdesk/ folder. Settings and
backups go to SCRATCH_DIR too. Screenshots: SCRATCH_DIR/gui-*.png."""
import os
import sys
import traceback
from pathlib import Path

D = Path(sys.argv[1]).resolve()
os.environ["XDG_CONFIG_HOME"] = str(D / "cfg")
os.environ["XDG_DATA_HOME"] = str(D / "data")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from bibdesklinux import bibfile  # noqa: E402
from bibdesklinux.app import Application  # noqa: E402

LIB = D / "biblio.bib"
results = []


def shot(win, name):
    w, h = win.get_width(), win.get_height()
    snap = Gtk.Snapshot()
    Gtk.WidgetPaintable(widget=win).snapshot(snap, w, h)
    node = snap.to_node()
    if node:
        win.get_renderer().render_texture(node, None).save_to_png(str(D / f"gui-{name}.png"))


def check(name, cond):
    results.append((name, bool(cond)))
    print(("ok   " if cond else "FAIL ") + name, flush=True)


def walk(w):
    yield w
    c = w.get_first_child()
    while c is not None:
        yield from walk(c)
        c = c.get_next_sibling()


def steps(app, win):
    before = LIB.read_text("utf-8")
    items0 = bibfile.parse(before)

    def only_changed(keys, groups=False):
        after = LIB.read_text("utf-8")
        a = {i.text(after) for i in bibfile.parse(after)}
        for it in items0:
            if it.kind == "entry" and it.key in keys:
                continue
            if groups and it.kind == "comment" and "Groups{" in it.text(before)[:40]:
                continue
            if it.text(before) not in a:
                return False
        return True

    yield 300
    check("open file shown", win.file_label.get_text().startswith("biblio.bib"))

    # a change synced from the Mac, written as Syncthing does (a new file renamed over the
    # library): the app reloads by itself
    text = LIB.read_text("utf-8")
    assert "@book{Kopnin:01," in text
    tmp = LIB.with_name(".syncthing.biblio.bib.tmp")
    tmp.write_text(text.replace("@book{Kopnin:01,", "@book{Kopnin:01b,", 1), "utf-8")
    os.replace(tmp, LIB)
    yield 3000
    check("reloaded after a synced change", win.lib.entry("Kopnin:01b") is not None
          and win.lib.entry("Kopnin:01") is None)
    before = LIB.read_text("utf-8")
    items0 = bibfile.parse(before)

    # sidebar sections fold, and stay folded in the settings
    def shown_rows(kind):
        out, i = [], 0
        while (r := win.groups.get_row_at_index(i)) is not None:
            if getattr(r, "kind", None) == kind and r.get_visible():
                out.append(r)
            i += 1
        return out
    n_static = len(shown_rows("static"))
    win.fold_section("static", True)
    check("static section folds", n_static > 0 and not shown_rows("static")
          and app.settings["folded_sections"] == ["static"])
    win.refresh()
    check("folded after refresh", not shown_rows("static"))
    win.fold_section("static", False)
    check("static section unfolds", len(shown_rows("static")) == n_static)

    # sorting by a column (done in Python from each column's places): order and selection kept
    win.select_keys(["Paya:PRB24"])
    yield 100
    from bibdesklinux.tex import fold
    win.columns.sort_by_column(win._cols["Title"], Gtk.SortType.ASCENDING)
    yield 200
    titles = [fold(win.sorted.get_item(i).entry.title).lower() for i in range(win.sorted.get_n_items())]
    check("sorted by title", titles == sorted(titles) and win.selected_keys() == ["Paya:PRB24"])
    win.columns.sort_by_column(win._cols["Added"], Gtk.SortType.DESCENDING)
    yield 200
    added = [win.sorted.get_item(i).entry.date_added for i in range(win.sorted.get_n_items())]
    check("sorted by date added, newest first", added == sorted(added, reverse=True))

    # columns are shown and hidden from the headers' menu
    year = win._cols["Year"]
    check("header menu", year.get_header_menu() is win.column_menu and win.column_menu.get_n_items() == 15)
    win.lookup_action("column-year").change_state(GLib.Variant.new_boolean(False))
    win.lookup_action("column-type").change_state(GLib.Variant.new_boolean(True))
    check("column toggled", not year.get_visible() and win._cols["Type"].get_visible()
          and app.settings["columns"]["Year"] is False)
    win.lookup_action("column-year").change_state(GLib.Variant.new_boolean(True))
    win.lookup_action("column-type").change_state(GLib.Variant.new_boolean(False))

    win.select_keys(["Paya:PRB24"])
    yield 300
    check("side pane shows no editor", win.details.editor is None)
    labels = [w for w in walk(win.details) if isinstance(w, Gtk.Label)]
    check("side pane shows the reference", any(lab.get_label() == "Phys. Rev. B, <b>109</b>, 115428 (2024)"
                                               for lab in labels))
    rows = [w for w in walk(win.columns) if type(w).__name__ == "GtkColumnViewRowWidget"]
    odd = [r for r in rows if r.has_css_class("odd")]
    check("alternate rows striped", rows and 0 < len(odd) < len(rows))
    pos = next(i for i in range(win.sorted.get_n_items()) if win.sorted.get_item(i).entry.key == "Paya:PRB24")
    win.columns.emit("activate", pos)  # a double-click on the entry
    yield 400
    ed = win.details.editor
    check("editor opens", ed is not None and ed.entry.key == "Paya:PRB24")
    shot(win, "editor")
    ed.fields["note"] if "note" in ed.fields else ed._add_field("note", "")
    ed.fields["note"].view.get_buffer().set_text("Checked on Linux")
    ed._kw_add("test-keyword, Majorana")
    yield 200
    shot(win, "editor-changed")
    check("editor is dirty", ed.dirty())
    check("save", ed.save())
    yield 300
    e = win.lib.entry("Paya:PRB24")
    check("note written", e.text("note") == "Checked on Linux")
    check("keywords written", "test-keyword" in e.keywords and "Majorana" in e.keywords)
    check("nothing else changed", only_changed({"Paya:PRB24"}))
    check("selection kept", win.selected_keys() == ["Paya:PRB24"])

    # rename the cite key: its static group follows
    groups_before = win.lib.groups_of(e)
    win.activate_action("win.edit", None)
    yield 300
    ed = win.details.editor
    ed.key_row.set_text("Paya:PRB24z")
    check("save renamed", ed.save())
    yield 300
    e = win.lib.entry("Paya:PRB24z")
    check("renamed key in groups", e is not None and win.lib.groups_of(e) == groups_before)
    check("rename touched only the entry and groups", only_changed({"Paya:PRB24"}, groups=True))

    # new entry
    win.activate_action("win.new-entry", None)
    yield 300
    ed = win.details.editor
    ed.fields["author"].row.set_text("Ölund, Kári and Smith, J.")
    ed.fields["title"].row.set_text("A new paper on Möbius strips")
    ed.fields["journal"].row.set_text("Physical Review Letters")
    ed.fields["year"].row.set_text("2026")
    ed._kw_add("new")
    shot(win, "new-entry")
    check("save new", ed.save())
    yield 300
    new = win.lib.entry("Olund:PRL26")
    check("new entry with BibDesk key", new is not None)
    check("new entry in TeX", new is not None and new.raw("author") == '{{\\"O}lund, K{\\\'a}ri and Smith, J.}')
    check("new entry first in file", [i for i in bibfile.parse(LIB.read_text("utf-8")) if i.kind == "entry"][0].key == "Olund:PRL26")

    # Ctrl+Shift+L: the BibTeX in the clipboard, added as a new entry
    def accel(action):
        return [Gtk.accelerator_parse(a)[1:] for a in app.get_accels_for_action(action)]
    check("shortcuts", accel("win.add-from-clipboard") == [Gtk.accelerator_parse("<Ctrl><Shift>l")[1:]]
          and accel("win.autofile") == [Gtk.accelerator_parse("<Ctrl><Shift>k")[1:]])
    win.get_display().get_clipboard().set("@article{x, author = {Zed, Alice}, title = {A pasted paper},\n"
                                          "journal = {Phys. Rev. B}, volume = {99}, year = {1999}}")
    yield 100
    win.activate_action("win.add-from-clipboard", None)
    for _ in range(30):  # the clipboard is read asynchronously (slower in the Flatpak)
        yield 100
        if win.lib.entry("Zed:PRB99") is not None:
            break
    yield 300
    check("entry added from the clipboard", win.lib.entry("Zed:PRB99") is not None
          and win.selected_keys() == ["Zed:PRB99"])

    # add to a group, from the action (as the context menu does)
    g = win.lib.static[1].name
    win.select_keys(["Olund:PRL26"])
    yield 200
    rows_before = [win.store.get_item(i) for i in range(win.store.get_n_items())]
    win.activate_action("win.add-to-group", GLib.Variant.new_string(g))
    yield 300
    check("added to group", "Olund:PRL26" in win.lib.static_group(g).keys)
    # the list is not rebuilt (a rebuild under a drag moved the selection to the first row):
    # the same rows, holding the new library's entries
    rows_after = [win.store.get_item(i) for i in range(win.store.get_n_items())]
    check("adding to a group keeps the list's rows", rows_after == rows_before
          and all(r.entry is win.lib.entry(r.entry.key) for r in rows_after[:50])
          and win.selected_keys() == ["Olund:PRL26"] and win.details.current() is win.lib.entry("Olund:PRL26"))
    # removed from the group shown: it leaves the list
    i = 0
    while (r := win.groups.get_row_at_index(i)) is not None and not (getattr(r, "kind", "") == "static"
                                                                      and r.name == g):
        i += 1
    win.groups.select_row(r)
    yield 300
    n_in = win.sorted.get_n_items()
    win.select_keys(["Olund:PRL26"])
    win.activate_action("win.remove-from-group", None)
    yield 300
    check("removed from the group shown", "Olund:PRL26" not in win.lib.static_group(g).keys
          and win.sorted.get_n_items() == n_in - 1)
    # Delete in a static group: out of the group, no question, still in the library
    win.select_keys(["Olund:PRL26"])
    win.activate_action("win.add-to-group", GLib.Variant.new_string(g))
    yield 300
    win.select_keys(["Olund:PRL26"])
    win.activate_action("win.delete", None)
    yield 300
    check("Delete in a static group only removes from it", win.get_visible_dialog() is None
          and "Olund:PRL26" not in win.lib.static_group(g).keys and win.lib.entry("Olund:PRL26") is not None
          and win.sorted.get_n_items() == n_in - 1)
    win.groups.select_row(win.groups.get_row_at_index(0))
    yield 300
    win.select_keys(["Olund:PRL26"])
    win.activate_action("win.add-to-group", GLib.Variant.new_string(g))
    yield 300

    # attach a PDF: AutoFile renames and moves it into Bibdesk/
    src = D / "download.pdf"
    src.write_bytes(b"%PDF-1.4 test")
    from bibdesklinux.filing import attach
    attach(win, "Olund:PRL26", [str(src)])
    yield 300
    e = win.lib.entry("Olund:PRL26")
    filed = D / "Bibdesk" / "Olund PRL 2026.pdf"
    check("PDF filed with BibDesk's name", filed.exists() and not src.exists())
    check("bdsk-file relative path", e.files and e.files[0].relative_path == "Bibdesk/Olund PRL 2026.pdf")
    win.select_keys(["Olund:PRL26"])
    yield 600
    shot(win, "filed")
    from bibdesklinux.pdfpreview import Preview

    def find(w, cls):
        if isinstance(w, cls):
            return w
        c = w.get_first_child()
        while c is not None:
            if (got := find(c, cls)) is not None:
                return got
            c = c.get_next_sibling()
    pv = find(win.details, Preview)
    # download.pdf is not a real PDF: the preview says so instead of failing
    check("preview of the attached PDF", pv is not None and pv.path == str(filed))

    # the static groups holding the selection are highlighted (Olund:PRL26 is in group g)
    def group_row(name):
        i = 0
        while (r := win.groups.get_row_at_index(i)) is not None:
            if getattr(r, "kind", None) == "static" and r.name == name:
                return r
            i += 1
    held = {r.name for r in shown_rows("static") if r.has_css_class("holds-selection")}
    check("groups of the selection highlighted", g in held
          and held == set(win.lib.groups_of(win.lib.entry("Olund:PRL26"))))
    win.selection.unselect_all()
    yield 100
    check("no highlight without a selection", not group_row(g).has_css_class("holds-selection"))
    win.select_keys(["Olund:PRL26"])
    yield 200

    # group counts in badges, switched off and on from Appearance
    check("count badges", win.groups.has_css_class("badges"))
    app.settings["count_badges"] = False
    app.apply_appearance()
    check("count badges off", not win.groups.has_css_class("badges"))
    app.settings["count_badges"] = True
    app.apply_appearance()

    # Delete and Ctrl+Backspace in the list ask to delete the selection
    triggers = [s.get_trigger().to_string() for c in win.columns.observe_controllers()
                if isinstance(c, Gtk.ShortcutController) for s in c]
    check("Delete and Ctrl+Backspace on the list", any("Delete" in t and "<Control>BackSpace" in t for t in triggers))
    win.activate_action("win.delete", None)
    yield 300
    dlg = win.get_visible_dialog()
    check("delete asks first", dlg is not None and dlg.get_heading() == "Delete 1 entry?")
    dlg.emit("response", "cancel")
    dlg.force_close()
    yield 200
    check("not deleted on cancel", win.lib.entry("Olund:PRL26") is not None)

    # a right click on the cite key or the reference copies it
    from bibdesklinux.details import citation

    def right_click(w):
        for c in w.observe_controllers():
            if isinstance(c, Gtk.GestureClick) and c.get_button() == 3:
                c.emit("pressed", 1, 1.0, 1.0)
                return True
    got = []

    def read_clip():
        got.clear()
        win.get_display().get_clipboard().read_text_async(None, lambda c, r: got.append(c.read_text_finish(r)))
    check("right click on the cite key", right_click(win.details.heading))
    read_clip()
    yield 300
    check("cite key copied", got == ["Olund:PRL26"])
    head = next(w for w in walk(win.details) if isinstance(w, Gtk.Box) and w.get_tooltip_text()
                and "copy the reference" in w.get_tooltip_text())
    right_click(head)
    read_clip()
    yield 300
    cit = citation(win.lib.entry("Olund:PRL26"))
    check("reference copied", got == [cit] and cit == "K. Ölund, J. Smith. Physical Review Letters (2026).")

    # a double click on a row's file icon opens its files (here: recorded, not launched),
    # and not the editor; a single click opens nothing
    opened = []
    real_open = win.open_path
    win.open_path = opened.append

    class FakeClick:
        def set_state(self, state):
            pass

    class FakeItem:
        def get_item(self):
            return next(win.sorted.get_item(i) for i in range(win.sorted.get_n_items())
                        if win.sorted.get_item(i).entry.key == "Olund:PRL26")
    olund = next(i for i in range(win.sorted.get_n_items()) if win.sorted.get_item(i).entry.key == "Olund:PRL26")
    win._file_icon_pressed(FakeClick(), 1, 0, 0, FakeItem())
    yield 100
    check("single click on the icon opens no file", opened == [])
    win._file_icon_pressed(FakeClick(), 2, 0, 0, FakeItem())
    win.columns.emit("activate", olund)  # in case the row saw the double click too
    yield 300
    check("double click on the icon opens the linked files", opened == [str(filed)])
    check("double click on the icon opens no editor", win.details.editor is None)
    yield 400
    win.open_path = real_open

    # the side pane hides (the list takes its room) and comes back to edit
    win.activate_action("win.toggle-details", None)
    yield 300
    check("side pane hidden", not win.details.get_visible() and not app.settings["show_details"])
    shot(win, "no-details")
    win.activate_action("win.edit", None)
    yield 300
    check("editing shows the side pane", win.details.get_visible() and win.details_toggle.get_active()
          and win.details.editor is not None)
    win.details.editor.cancel()
    yield 200

    # Appearance: fonts for the panes and the cite keys
    app.settings["font_list"] = "Serif Italic 14"
    app.settings["font_key"] = "Serif"
    app.apply_appearance()
    css = app.appearance.to_string()
    check("list font in CSS", "columnview.data-table" in css and "14pt" in css and "italic" in css)
    check("cite key font in CSS", ".key-label" in css and "Serif" in css)
    yield 300
    shot(win, "fonts")
    app.settings["font_list"] = app.settings["font_key"] = ""
    app.apply_appearance()
    check("fonts reset", app.appearance.to_string().strip() == "")

    # change the year, then AutoFile renames the file
    ch = win.lib.change()
    ch.set_text(e, "year", "2025")
    ch.commit()
    win.refresh(["Olund:PRL26"])
    from bibdesklinux.filing import autofile, unlink
    autofile(win, ["Olund:PRL26"])
    yield 300
    e = win.lib.entry("Olund:PRL26")
    check("AutoFile renamed", (D / "Bibdesk" / "Olund PRL 2025.pdf").exists() and not filed.exists()
          and e.files[0].relative_path == "Bibdesk/Olund PRL 2025.pdf")
    unlink(win, "Olund:PRL26", "bdsk-file-1", trash=False)
    yield 300
    check("unlinked", not win.lib.entry("Olund:PRL26").files and (D / "Bibdesk" / "Olund PRL 2025.pdf").exists())

    # a change from the Mac while editing: the edit is applied to the new version
    win.select_keys(["Miao:26"])
    yield 200
    win.activate_action("win.edit", None)
    yield 300
    ed = win.details.editor
    ed.fields["title"].row.set_text("Edited title on Linux")
    t = LIB.read_text("utf-8")
    LIB.write_text(t.replace("@article{Yu:26,", "@article{Yu:26,\n\tannote = {from the Mac},", 1), "utf-8")
    check("save after a change on disk", ed.save())
    yield 300
    check("Mac change kept", "annote = {from the Mac}" in LIB.read_text("utf-8"))
    check("Linux edit written", win.lib.entry("Miao:26").text("title") == "Edited title on Linux")

    # changes made by another program (the scripting interface): pending, shown, saved from the bar
    doc = win.doc
    pid = next(p["id"] for p in doc.publications([]) if p["cite key"] == "Miao:26")
    disk = LIB.read_text("utf-8")
    doc.set_field(pid, "note", "from a script")
    yield 300

    def shown(pid):
        return next((win.sorted.get_item(i).entry for i in range(win.sorted.get_n_items())
                     if win.sorted.get_item(i).entry.id == pid), None)
    e = shown(pid)
    check("pending change shown in the list", e is not None and e.pending and e.text("note") == "from a script")
    check("pending bar shown", win.pending_revealer.get_reveal_child())
    check("pending change not written", LIB.read_text("utf-8") == disk)
    win.select_ids([pid])
    yield 200
    win.activate_action("win.edit", None)
    yield 200
    check("editor refused on an entry with pending changes", win.details.editor is None)
    shot(win, "pending")
    check("saved from the bar", win.save_pending() and "from a script" in LIB.read_text("utf-8"))
    yield 300
    check("bar hidden after saving", not win.pending_revealer.get_reveal_child())
    doc.set_field(pid, "note", "discard me")
    yield 200
    win.discard_pending()
    yield 200
    check("discarded from the bar", not doc.modified() and "discard me" not in LIB.read_text("utf-8")
          and not shown(pid).pending)

    # Show: an entry hidden by the search is shown (search cleared) and selected
    win.search.set_text("zzzz-no-such-entry")
    yield 500
    win.show_ids([pid])
    yield 300
    check("Show clears the search and selects", win.search.get_text() == ""
          and [e.id for e in win.selected()] == [pid])

    # a reload keeps the selection, the scroll position and the group
    n = win.sorted.get_n_items()
    far = win.sorted.get_item(n - 3).entry
    win.select_ids([far.id])
    yield 500
    adj = win.list_scroll.get_vadjustment()
    top = adj.get_value()
    t = LIB.read_text("utf-8")
    tmp = LIB.with_name(".syncthing.biblio.bib.tmp")
    tmp.write_text(t.replace("@article{Yu:26,", "@article{Yu:26,\n\tannote = {reload test},", 1), "utf-8")
    os.replace(tmp, LIB)
    yield 3000
    check("reloaded", "reload test" in win.lib.entry("Yu:26").text("annote"))
    check("reload keeps the selection", [e.id for e in win.selected()] == [far.id])
    check("reload keeps the scroll position", top > 0 and abs(win.list_scroll.get_vadjustment().get_value() - top) < 2)

    # the file gone for a while: said once in the banner, no dialogs piling up every 2 s
    away = LIB.with_name("biblio.away")
    os.replace(LIB, away)
    yield 5000
    check("library gone: in the banner, no dialog", win.get_visible_dialog() is None
          and win.banner.get_revealed() and "could not be read" in win.banner.get_title())
    check("library gone: its entries still shown", win.sorted.get_n_items() == n)
    shot(win, "library-gone")
    win.reload(force=True)  # asked for (Ctrl+R): one dialog
    yield 2500
    dlg = win.get_visible_dialog()
    check("library gone: Reload says so", dlg is not None)
    dlg.force_close()
    yield 300
    check("library gone: that dialog only", win.get_visible_dialog() is None)
    os.replace(away, LIB)
    yield 2500
    check("library back: the banner goes", "could not be read" not in win.banner.get_title()
          or not win.banner.get_revealed())
    win.select_keys(["Miao:26"])
    yield 300

    # the editor and a change on disk to the same field: it asks
    win.activate_action("win.edit", None)
    yield 300
    ed = win.details.editor
    ed.fields["title"].row.set_text("Title from Linux")
    ed._kw_add("from-linux")
    t = LIB.read_text("utf-8")
    old_title = win.lib.entry("Miao:26").raw("title")
    LIB.write_text(t.replace(f"title = {old_title}", "title = {Title from the Mac}", 1).replace(
        "@article{Miao:26,", "@article{Miao:26,\n\tkeywords = {from-mac},", 1), "utf-8")
    check("a clash asks first", not ed.save())
    yield 300
    dlg = win.get_visible_dialog()
    check("clash dialog", dlg is not None and "Changed on Disk" in dlg.get_heading())
    shot(win, "clash")
    dlg.emit("response", "mine")
    dlg.force_close()
    yield 400
    e = win.lib.entry("Miao:26")
    check("Use Mine writes the edit", e.text("title") == "Title from Linux")
    check("keywords merged as sets", e.keywords == ["from-mac", "from-linux"])

    # the editor and its entry deleted on disk: it asks before adding it again
    win.select_keys(["Zed:PRB99"])
    yield 200
    win.activate_action("win.edit", None)
    yield 300
    ed = win.details.editor
    ed._add_field("note", "kept")
    t = LIB.read_text("utf-8")
    a = t.index("@article{Zed:PRB99,")
    b = t.index("\n@", a)
    LIB.write_text(t[:a] + t[b + 1:], "utf-8")
    check("deleted on disk: asks", not ed.save() and win.lib.entry("Zed:PRB99") is None)
    yield 300
    dlg = win.get_visible_dialog()
    check("deleted dialog", dlg is not None and "Deleted on Disk" in dlg.get_heading())
    dlg.emit("response", "add")
    dlg.force_close()
    yield 400
    e = win.lib.entry("Zed:PRB99")
    check("added again with the edit", e is not None and e.text("note") == "kept")

    # a previewed PDF that disappears: no crash, shown as missing
    pdf = D / "gone.pdf"
    pdf.write_bytes(b"%PDF-1.4 soon gone")
    attach(win, "Zed:PRB99", [str(pdf)])
    yield 300
    win.select_keys(["Zed:PRB99"])
    yield 500
    filed_now = win.lib.entry("Zed:PRB99").file_paths()[0]
    os.unlink(filed_now)
    pv = find(win.details, Preview)
    if pv is not None:
        pv.show_page(1)
    win.refresh()
    yield 400
    labels = [w.get_label() for w in walk(win.details) if isinstance(w, Gtk.Label)]
    check("disappeared PDF shown as missing", any("missing on this computer" in (lab or "") for lab in labels)
          or any("missing on this computer" in (getattr(w, "get_subtitle", lambda: "")() or "")
                 for w in walk(win.details)))

    # the side pane shows the keywords as pills
    win.select_keys(["Miao:26"])
    yield 400
    pills = [w.get_label() for w in walk(win.details) if isinstance(w, Gtk.Label) and w.has_css_class("keyword-chip")]
    check("keywords as pills in the side pane", pills == win.lib.entry("Miao:26").keywords and pills)

    # a keyword suggestion clicked: the focus stays in the keywords field, the pane doesn't jump
    win.activate_action("win.edit", None)
    yield 400
    ed = win.details.editor
    from gi.repository import Graphene
    adj = win.details.scroll.get_vadjustment()
    ok, pt = ed.kw_entry.compute_point(ed, Graphene.Point())
    adj.set_value(max(0, pt.y + 40 - adj.get_page_size()))
    yield 200
    ed.kw_entry.grab_focus()
    ed.kw_entry.set_text("Majo")
    yield 200
    b = ed.kw_suggest.get_first_child()
    top = adj.get_value()
    if b is not None:
        b.grab_focus()  # as a click would, before the fix
        b.emit("clicked")
    yield 400
    focus = win.get_focus()
    check("keyword suggestion keeps the pane still", b is not None and focus is not None
          and focus.is_ancestor(ed.kw_entry) and abs(adj.get_value() - top) < 2)
    ed.cancel()
    yield 200

    # a long abstract: its full size (within the limit) at once, not when a key is typed elsewhere
    win.select_keys(["Dickel:18"])
    yield 300
    win.activate_action("win.edit", None)
    yield 400
    ed = win.details.editor
    from bibdesklinux.editing import MAX_TEXT_HEIGHT
    frame = ed.fields["abstract"].frame
    h0 = frame.get_height()
    ed.kw_entry.grab_focus()
    ed.kw_entry.set_text("q")
    yield 300
    check("abstract at its size at once", h0 >= MAX_TEXT_HEIGHT and frame.get_height() == h0)
    kids = []
    c = ed.get_first_child()
    while c is not None:
        kids.append(c)
        c = c.get_next_sibling()
    check("keywords above the fields", kids.index(ed.kw_entry.get_ancestor(Adw.PreferencesGroup))
          < kids.index(ed.group))
    check("Save and Cancel in the pane's top row, out of the scrolled part",
          ed.bar.is_ancestor(win.details.top) and not ed.bar.is_ancestor(win.details.scroll)
          and win.details.top.get_visible_child_name() == "edit")
    win.details.scroll.get_vadjustment().set_value(10000)
    yield 200
    shot(win, "editor-scrolled")
    ed.kw_entry.set_text("")
    ed.cancel()
    yield 200
    check("the entry's row back after editing", win.details.top.get_visible_child_name() == "view")

    # a smart group, made from the + button under the groups, edited and deleted
    m = win.new_group_button.get_menu_model()
    check("+ under the groups offers both kinds",
          [m.get_item_attribute_value(i, "action", None).get_string() for i in range(m.get_n_items())]
          == ["win.new-group", "win.new-smart-group"])
    smart0 = LIB.read_text("utf-8")
    win.activate_action("win.new-smart-group", None)
    yield 400
    dlg = win.get_visible_dialog()
    check("smart group dialog", dlg is not None and dlg.get_title() == "New Smart Group")
    shot(win, "smart-new")
    dlg.name_row.set_text("Linux smart")
    row = dlg.conditions()[0]
    row.key.set_selected(row.keys.index("Title"))
    row.entries[0].set_text("Andreev")
    dlg.add_condition(after=row)
    row2 = dlg.conditions()[1]
    row2.key.set_selected(row2.keys.index("Date-Added"))
    from bibdesklinux import groups as G
    row2.comparison.set_selected(row2.comps.index(G.IN_LAST))
    row2.spins[0].set_value(3)
    row2.period.set_selected(2)  # months
    dlg.conjunction.set_selected(1)
    yield 200
    shot(win, "smart-filled")
    dlg.on_save()
    yield 400
    g = next((g for g in win.lib.smart if g.name == "Linux smart"), None)
    check("smart group written", g is not None and g.conjunction == 1
          and [(c.key, c.comparison, c.value) for c in g.conditions]
          == [("Title", G.CONTAIN, "Andreev"), ("Date-Added", G.IN_LAST, "3 3")])
    check("new smart group shown", win.group == ("smart", "Linux smart") and win.get_visible_dialog() is None)
    now = LIB.read_text("utf-8")
    kept = {i.text(now) for i in bibfile.parse(now)}
    check("smart group: nothing else changed", all(i.text(smart0) in kept for i in bibfile.parse(smart0)
                                                   if "Smart Groups{" not in i.text(smart0)[:40]))
    win.activate_action("win.edit-smart-group", GLib.Variant.new_string("Linux smart"))
    yield 400
    dlg = win.get_visible_dialog()
    check("edit dialog filled", dlg is not None and dlg.name_row.get_text() == "Linux smart"
          and len(dlg.conditions()) == 2 and dlg.conditions()[1].spins[0].get_value() == 3)
    dlg.name_row.set_text("Linux smarter")
    dlg.remove_condition(dlg.conditions()[1])
    dlg.on_save()
    yield 400
    check("smart group edited", [g.name for g in win.lib.smart][-1] == "Linux smarter"
          and len(win.lib.smart[-1].conditions) == 1 and win.group == ("smart", "Linux smarter"))
    win.activate_action("win.delete-smart-group", GLib.Variant.new_string("Linux smarter"))
    yield 300
    dlg = win.get_visible_dialog()
    dlg.emit("response", "delete")
    dlg.force_close()
    yield 300
    check("smart group deleted, the file as before", LIB.read_text("utf-8") == smart0)

    # the columns' order and widths are remembered
    win.columns.insert_column(0, win._cols["Year"])
    win._cols["Title"].set_fixed_width(420)
    yield 800
    check("column order saved", app.settings["column_order"][0] == "Year")
    check("column width saved", app.settings["column_widths"].get("Title") == 420)
    from bibdesklinux.window import Window
    w2 = Window(app, None)  # a new window: the same columns
    first = w2.columns.get_columns().get_item(0)
    check("column order and width restored", first is w2._cols["Year"]
          and w2._cols["Title"].get_fixed_width() == 420)
    w2.destroy()

    # preferences
    check("session remembered", app.settings["session"] == [str(LIB)])
    win.activate_action("win.preferences", None)
    yield 500
    shot(win, "prefs")
    dlg = win.get_visible_dialog()
    pages = [w for w in walk(dlg) if isinstance(w, Adw.PreferencesPage) and w.get_title()]  # (not the search's)
    check("preferences in tabs", [p.get_title() for p in pages] == ["General", "Cite Key", "AutoFile", "Appearance"])
    dlg.set_visible_page(pages[-1])
    yield 300
    shot(win, "prefs-appearance")
    dlg.set_visible_page(pages[0])
    dlg.file_check.set_active(True)
    yield 100
    from bibdesklinux.settings import Settings, launch_paths
    saved = Settings()  # as the next launch reads it
    check("launch with the chosen library", saved["launch"] == "file" and saved["default_library"] == str(LIB)
          and launch_paths(saved) == [str(LIB)])
    yield 100
    app.quit()


def main():
    app = Application()
    # its own instance: never a window of the app already running (and no private
    # D-Bus session either: its document portal unmounts the desktop's on exit)
    app.set_flags(app.get_flags() | Gio.ApplicationFlags.NON_UNIQUE)

    def go(*a):
        win = app.get_active_window()
        gen = steps(app, win)

        def tick():
            try:
                ms = next(gen)
            except StopIteration:
                return False
            except Exception:
                traceback.print_exc()
                results.append(("exception", False))
                app.quit()
                return False
            GLib.timeout_add(ms, tick)
            return False
        GLib.timeout_add(800, tick)
    app.connect("activate", lambda *a: GLib.idle_add(go))
    app.connect("open", lambda *a: GLib.idle_add(go))
    app.run([sys.argv[0], str(LIB)])
    bad = [n for n, ok in results if not ok]
    print(f"{len(results) - len(bad)}/{len(results)} checks passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
