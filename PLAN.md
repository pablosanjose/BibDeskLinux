# BibDeskLinux: plan

A small GNOME app to view and edit a BibDesk library (`.bib`) on Linux, without ever making the
file unreadable or lossy for BibDesk on a Mac. Not a BibDesk clone: the minimum needed to browse,
edit entries and keywords, generate cite keys and file PDFs, the way BibDesk does them.

## The compatibility contract

These hold at every stage; the tests check them.

1. **Surgical writes.** A change rewrites only the entries it touches. Every other byte of the
   file stays as it was: the `%%` header, all other entries, `@string`/`@preamble` items and
   BibDesk's `@comment{BibDesk … Groups{…}}` blocks. Before a write, the new text is parsed and
   compared with the old one: anything other than the intended change refuses the write.
2. **BibDesk's own format.** Changed and new entries are written as BibDesk writes them: a tab
   before each field, lowercase names, ordinary fields alphabetically, then `bdsk-file-N`, then
   `bdsk-url-N`, the closing brace after the last field, accented letters in TeX (`{\"o}`),
   `date-added`/`date-modified` as `YYYY-MM-DD HH:MM:SS +ZZZZ`. Group blocks are written by
   Python's `plistlib`, which reproduces BibDesk's XML plists byte for byte (checked on the real
   library).
3. **BibDesk's file links.** PDFs are linked with `bdsk-file-N` (a base64 binary plist with
   `relativePath`), never JabRef's `file` field. Existing links (with the Mac's `bookmark`) are
   kept untouched; BibDesk adds its bookmark to a link made on Linux when it next saves.
4. **Never over a newer file.** Writes are compare-and-swap (refused if the file changed since it
   was read), go through a temporary file renamed over the library (named `.syncthing.*.tmp`,
   which Syncthing ignores), and keep a gzip backup first. No write while Syncthing is still
   syncing the library's folder or has left a `*.sync-conflict-*` copy next to it. A change on
   disk reloads the library in the app.
5. **Cite keys and file names as BibDesk makes them**, from BibDesk's format strings (same
   specifiers, same sanitizing, same `%u`/`%n` uniqueness). When a cite key changes, static
   groups that list it are updated, as BibDesk does.

## Stages

Each stage ends with its tests passing and a check on a copy of the real library.

1. **Core library (no GUI).** `bibfile.py` (reader and surgical writer, ported from arXiv-AI),
   `tex.py` (TeX ↔ Unicode), `names.py` (BibTeX names), `formats.py` (BibDesk's format parser),
   `links.py` (`bdsk-file`, `bdsk-url`), `groups.py` (static and smart groups: read, evaluate,
   edit), `safety.py` (Syncthing, conflict copies), `library.py` (the model: entries, groups,
   transactions with checks and backups), `settings.py`. Tests with synthetic libraries; a
   read-only check script on a copy of the real one (round trip, cite keys and PDF names
   compared with BibDesk's).
2. **Browse (GTK4 + libadwaita).** Open a library (recent files); sidebar with Library, static
   and smart groups; entry list (cite key, authors, year, title, journal), sortable; search
   across fields; a details pane (fields, abstract, keywords, links); open PDF or URL; reload
   when the file changes on disk.
3. **Edit.** Field editor (type, cite key, fields; add and remove fields), keywords as tags,
   generate cite key, new / duplicate / delete entries, paste BibTeX to add, add to and remove
   from static groups (and new, renamed, deleted groups). Each change is one checked write.
4. **PDFs.** Attach a PDF (file chooser or drag and drop) and AutoFile it: renamed with the PDF
   format and moved into the papers folder, linked with `bdsk-file`; re-file after the entry
   changes; open, show in folder, unlink (optionally to the trash); missing files flagged.
5. **Flatpak.** App id `io.github.pablosanjose.BibDeskLinux`, GNOME 49 runtime (GTK4,
   libadwaita and PyGObject included, no other dependencies), desktop file, metainfo, icon;
   access to the home folder (relative PDF paths and the rename-over write need the real path,
   which the file portal does not give), Syncthing's config read-only, network for Syncthing's
   local API. Built with `org.flatpak.Builder`, installed per user, tried on Bazzite GNOME.
6. **Later, if wanted.** Import by arXiv id or DOI; smart group editor; preferences for more of
   BibDesk's options.
7. **Scripting.** A D-Bus interface after BibDesk's AppleScript dictionary (spec:
   `~/Repositories/arXiv-AI/SPEC-for-BibDeskLinux.md`): documents, publications by stable ids,
   fields, import (BibTeX, arXiv), cite keys, linked files and AutoFile, linked URLs, show, save.
   Changes pending until Save, merged with changes on disk, discarded when a save fails.
   `scripting.py` (the logic, no D-Bus), `dbus.py` (the thin layer), `arxiv.py` (BibDesk's arXiv
   parser), D-Bus activation from the Flatpak.

## State (2026-12-13, evening)

- **Stages 1–5 done**, tested on copies of the real library (never on the library itself):
  32 unit tests; `tools/gui_check.py` (22 checks driving the real window: edit, rename a grouped
  key, new entry, groups, attach + AutoFile + re-file + unlink, an edit saved after a change on
  disk) passes on the host and inside the Flatpak runtime; `tools/check_library.py` on the real
  library: 3,331/3,331 entries and the group block rewritten byte for byte; the cite key format
  reproduces 3,222 of 3,331 keys, the file format 2,663 of 2,898 PDF names (the misses are
  imported keys and files named by older settings).
- Found on the way: the library's formats are `%a1:%c{Journal}0%y%u0` (the `0` keeps short words
  in the acronym: "Phys. Rev. B" → PRB) and `%a1 %c{Journal}0 %Y%u0` with BibDesk's clean option
  4 (ASCII file names) since about 2019.
- Added beyond the plan: undo of the last changes (only while the file is still as this app
  left it; filed PDFs are moved back), copy cite key / \cite / BibTeX, keyword groups in the
  sidebar.
- **Still to check on the Mac:** open in BibDesk a copy with entries made here; a PDF linked here
  (only `relativePath`, no bookmark) must open, and BibDesk should add its bookmark when it next
  saves. Compare the format strings with BibDesk's Settings.
- **Stage 7 done** (0.2.0): 65 unit tests, `tools/gui_check.py` 58 checks (host and Flatpak
  runtime), `tools/dbus_check.py` 35 checks through `busctl` (source tree and installed Flatpak,
  started by D-Bus activation on a private bus). Stage 6: the arXiv import exists, through
  scripting only.
