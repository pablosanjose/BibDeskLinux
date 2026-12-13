# BibDesk Linux

A small GNOME app to view and edit a [BibDesk](https://bibdesk.sourceforge.io/) library (`.bib`)
on Linux, for a library shared with a Mac (through Syncthing, Dropbox…). It is not a BibDesk
clone. It does the everyday things, the way BibDesk does them, and it never changes the file in a
way BibDesk wouldn't:

- browse and search the library, by BibDesk's static and smart groups and by keyword (each
  sidebar section folds); choose the list's columns by right-clicking a column header;
- a side pane as BibDesk's: title, authors and reference, then the entry's PDFs, previewed a page
  at a time, and its web links; the record itself opens there, ready to edit, with a double click;
- edit entries: type, cite key, any field, keywords (as chips, with completion), static groups;
- new entries, typed in or pasted as BibTeX; delete entries;
- generate cite keys with BibDesk's format (`%a1:%c{Journal}0%y%u0` …);
- attach PDFs and AutoFile them: renamed with BibDesk's file format and moved into the papers
  folder, linked so BibDesk finds them; re-file, open, show, unlink;
- static groups: add to them (drag entries onto a group, or the context menu), remove, create,
  rename, delete;
- undo the last changes.

## Why not JabRef?

Saving a BibDesk library from JabRef 5 drops BibDesk's group blocks and turns BibDesk's PDF links
into JabRef `file` fields that BibDesk doesn't read. This app writes the file the way BibDesk
does.

## How it keeps the library BibDesk's

- **Only what changed is written.** A change rewrites the entries it touches, and every other byte
  of the file (header, other entries, `@string`s, BibDesk's group blocks) stays as it was. Before
  writing, the app parses the new text and checks that nothing else differs; otherwise it refuses.
- **In BibDesk's own format.** Changed entries are written as BibDesk writes them (tab-indented,
  fields in BibDesk's order, accents as TeX, `date-modified` updated). Tested on a real library:
  every one of its 3,331 entries, written back, is byte for byte what BibDesk wrote, and so are
  the group blocks.
- **BibDesk's links.** PDFs are linked with `bdsk-file-N` (the path relative to the library).
  BibDesk adds its macOS bookmark to a link made here the next time it saves the entry.
- **Never over a newer file.** If the library changed on disk since it was read (the Mac saved,
  a sync arrived), nothing is written: the app reloads and applies the edit again to the new
  version, field by field. No write while Syncthing is still syncing the library's folder or has
  left a `*.sync-conflict-*` copy. The library is replaced by renaming a complete new file over
  it, never written in place.
- **Backups.** A compressed copy of the library is kept before each change (the last 30, in
  `~/.var/app/io.github.pablosanjose.BibDeskLinux/data/bibdesklinux/backups/` for the Flatpak).

On the Mac, BibDesk notices that the file changed and offers to reload it. Avoid editing on both
computers at the same moment: whichever saves second wins for the whole file on the Mac side.

## Install (Flatpak)

Needs the GNOME 49 runtime (`flatpak install flathub org.gnome.Platform//49` if it isn't there).

```
flatpak/build.sh            # builds and installs for your user
flatpak/build.sh --bundle   # also writes BibDeskLinux.flatpak, to install elsewhere
```

Then open **BibDesk Linux** from the app grid, or `flatpak run io.github.pablosanjose.BibDeskLinux
[library.bib]`. To remove it: `flatpak uninstall --user io.github.pablosanjose.BibDeskLinux`.
`flatpak/io.github.pablosanjose.BibDeskLinux.yml` is a regular `flatpak-builder` manifest for the
same build.

Without Flatpak, from the source tree (needs GTK 4 and libadwaita ≥ 1.7 with PyGObject, as on
any recent GNOME): `python3 -m bibdesklinux [library.bib]`.

## First use

1. **Set the formats.** Preferences › Cite Keys and AutoFile: copy the format strings and clean
   options from BibDesk › Settings on the Mac. The defaults are `%a1:%c{Journal}0%y%u0` and
   `%a1 %c{Journal}0 %Y%u0` with ASCII file names; the Example rows show what they give for the
   selected entry.
2. **Try it on a copy first** (`cp biblio.bib /tmp/test.bib`), then open the copy in BibDesk on
   the Mac and check the entries you changed.

At launch the app reopens the libraries of the last session, or always one chosen library:
Preferences › Application Launch.

## Keyboard

| | |
|---|---|
| Ctrl+F | search |
| Ctrl+N | new entry |
| Ctrl+Shift+V | new entries from pasted BibTeX |
| Ctrl+Shift+L | new entries from the BibTeX in the clipboard, at once |
| Ctrl+E | edit the selected entry; in the editor Ctrl+S saves, Escape cancels |
| Ctrl+K | generate cite keys for the selected entries |
| Ctrl+Shift+C / Ctrl+Alt+C | copy cite keys / BibTeX |
| Ctrl+Shift+A | attach a file (or drop it on the side pane) |
| Ctrl+Shift+K | AutoFile the linked files not filed yet |
| Ctrl+Delete | delete the selected entries |
| Enter / double click | edit the entry in the side pane |
| Ctrl+Shift+O | open the entry's linked file (or its web link); double click on the preview also opens it |
| F9 | show or hide the groups |

## Not done (yet)

Smart groups are shown but not edited; no import by DOI or arXiv id; no file bookmarks for macOS
(BibDesk makes them); libraries must be UTF-8 (BibDesk's default).

## Development

The PDF preview uses Poppler (`gir1.2-poppler`, installed on most GNOME desktops) or, failing that,
pypdfium2. The Flatpak bundles pypdfium2 (a wheel with PDFium built in), because the GNOME runtime
has no Poppler.

- `python3 -m unittest discover -s tests`: the core (parser, writer, formats, groups, undo).
- `python3 tools/gui_check.py DIR`: drives the real app on `DIR/biblio.bib` (a copy) and checks
  what it writes; screenshots in `DIR`.
- `python3 tools/check_library.py COPY.bib --formats`: read-only checks against a real library
  (round trip, group blocks, how many cite keys and PDF names the formats reproduce).

See `PLAN.md` for the design and its stages.
