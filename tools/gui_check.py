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
from gi.repository import GLib, Gtk  # noqa: E402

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


def steps(app, win):
    before = LIB.read_text("utf-8")
    items0 = bibfile.parse(before)

    def only_changed(keys, groups=False):
        after = LIB.read_text("utf-8")
        a = {i.text(after) for i in bibfile.parse(after)}
        for it in items0:
            if it.kind == "entry" and it.key in keys:
                continue
            if groups and it.kind == "comment" and "Static Groups" in it.text(before):
                continue
            if it.text(before) not in a:
                return False
        return True

    yield 300
    win.select_keys(["Paya:PRB24"])
    yield 300
    win.activate_action("win.edit", None)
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

    # add to a group, from the action (as the context menu does)
    g = win.lib.static[1].name
    win.select_keys(["Olund:PRL26"])
    yield 200
    win.activate_action("win.add-to-group", GLib.Variant.new_string(g))
    yield 300
    check("added to group", "Olund:PRL26" in win.lib.static_group(g).keys)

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
    yield 300
    shot(win, "filed")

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

    # preferences
    win.activate_action("win.preferences", None)
    yield 500
    shot(win, "prefs")
    yield 100
    app.quit()


def main():
    app = Application()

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
