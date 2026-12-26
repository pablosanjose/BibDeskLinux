# BibDesk Linux

A small GNOME app to view and edit a [BibDesk](https://bibdesk.sourceforge.io/) library (`.bib`)
on Linux, for a library shared with a Mac (through Syncthing, Dropbox…). It is not a BibDesk
clone. It does the everyday things, the way BibDesk does them, and it never changes the file in a
way BibDesk wouldn't:

- browse and search the library, by BibDesk's static and smart groups and by keyword (each
  sidebar section folds); choose the list's columns by right-clicking a column header (their
  order and widths are remembered); the
  static groups that hold the selected entries are highlighted;
- a side pane as BibDesk's: title, authors and reference, its keywords, then the entry's PDFs, previewed a page
  at a time, and its web links; the record itself opens there, ready to edit, with a double click.
  A right click on the cite key or the reference copies it. The pane can be hidden (Shift+F9);
  a double click on a row's file icon opens its linked files;
- your own fonts for each pane and for cite keys (Preferences › Appearance);
- edit entries: type, cite key, any field, keywords (as chips, with completion), static groups;
- new entries, typed in or pasted as BibTeX; delete entries;
- generate cite keys with BibDesk's format (`%a1:%c{Journal}0%y%u0` …);
- attach PDFs and AutoFile them: renamed with BibDesk's file format and moved into the papers
  folder, linked so BibDesk finds them; re-file, open, show, unlink;
- static groups: add to them (drag entries onto a group, or the context menu), remove, create,
  rename, delete;
- smart groups: create (the + under the groups, or the context menu), edit (double-click or the
  context menu) and delete, with BibDesk's conditions;
- undo the last changes;
- be driven by other programs over D-Bus, as BibDesk by AppleScript (see Scripting below).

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

1. **Set the formats.** Preferences › Cite Key and › AutoFile: copy the format strings and clean
   options from BibDesk › Settings on the Mac. The defaults are `%a1:%c{Journal}0%y%u0` and
   `%a1 %c{Journal}0 %Y%u0` with ASCII file names; the Example rows show what they give for the
   selected entry.
2. **Try it on a copy first** (`cp biblio.bib /tmp/test.bib`), then open the copy in BibDesk on
   the Mac and check the entries you changed.

At launch the app reopens the libraries of the last session, or always the default library:
Preferences › General › Default Library and Launch.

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
| Delete, Ctrl+Backspace (in the list), Ctrl+Delete | delete the selected entries (asks first); in a static group, remove them from the group (nothing is deleted) |
| Enter / double click | edit the entry in the side pane (on the file icon: open the linked files) |
| Ctrl+Shift+O | open the entry's linked file (or its web link); double click on the preview also opens it |
| F9 | show or hide the groups |
| Shift+F9 | show or hide the side pane (linked files and record) |

## Scripting (D-Bus)

Other programs can drive the app over D-Bus as they drive BibDesk with AppleScript: open a
library, read its publications, import BibTeX or an arXiv page, set fields and cite keys, link
and AutoFile PDFs, show entries, save. The app is then the only program that writes the library,
always through its checked, surgical write.

- Bus name `io.github.pablosanjose.BibDeskLinux` (session bus), object
  `/io/github/pablosanjose/BibDeskLinux`, interface `io.github.pablosanjose.BibDeskLinux.Scripting`.
- The app is D-Bus activatable: a call starts it without a window, and it quits about 30 s after
  the last call if no window was opened. `org.freedesktop.DBus.NameHasOwner` tells whether it
  runs, without starting it.
- A **document** is a library open in a window, named by the real path of its `.bib` file.
  A **publication id** is an opaque string, valid while the document is open: across reloads, a
  cite key change and a re-file, until the entry is deleted. (A cite key changed on the Mac looks
  like a deletion.)
- **Changes are pending until `Save`**, as in BibDesk: the window shows them, with a bar to save or
  discard them. `Save` writes them all as one checked write, merged field by field with any change
  made on disk meanwhile; a field changed on both sides is a conflict (keywords are merged as
  sets). **A failed save discards the pending changes**, so a document is never left modified.
  An edit in the app's own editor is written at once and doesn't count as pending.
- **Values** are read as in the file, without the outer braces (TeX accents as written; a macro
  such as `prb` as written). They are written as the editor writes them: Unicode accents become
  TeX, braces are added, a month abbreviation becomes BibTeX's month macro. Field names ignore
  case; a missing field reads `""`; setting `""` removes a field. `keywords` is an ordinary field.
- **Paths** must be in your home folder: the Flatpak sees no other files (its `/tmp` is its own).

| Method | Signature | Meaning (BibDesk's AppleScript) |
|---|---|---|
| `ListDocuments` | `() → as` | `documents`: the open libraries |
| `OpenDocument` | `(s path) → s` | `open`: the library's document, opened in a window if needed |
| `IsModified` | `(s doc) → b` | `modified of d`: changes from the interface are pending |
| `WhyNotWritable` | `(s doc) → s` | `""` if `Save` could write now, else why not (Syncthing, a conflict copy) |
| `Save` | `(s doc) → ()` | `save d` (see above) |
| `Revert` | `(s doc) → ()` | discard the pending changes |
| `GetPublications` | `(s doc, as fields) → aa{ss}` | `every publication of d`: `id`, `cite key`, `type` and the fields asked for, in file order |
| `GetField` | `(s doc, s id, s name) → s` | `value of field name of p` (also `cite key`, `type`) |
| `SetField` | `(s doc, s id, s name, s value) → ()` | `set value of field …`; updates `date-modified` |
| `SetCiteKey` | `(s doc, s id, s key) → ()` | `set cite key of p`; static groups follow |
| `GeneratedCiteKey` | `(s doc, s id) → s` | `generated cite key of p` (Preferences' format, unique in the document); changes nothing |
| `Import` | `(s doc, s source) → as` | `import d from source`: BibTeX text, or an arXiv abstract URL; the new ids |
| `Delete` | `(s doc, s id) → ()` | `delete p` (its files stay) |
| `GetLinkedFiles` | `(s doc, s id) → as` | `linked files of p`: absolute paths, missing ones too |
| `AddLinkedFile` | `(s doc, s id, s path, b at_start) → ()` | `add f to beginning/end of linked files of p` |
| `AutoFile` | `(s doc, s id, u index) → s` | `auto file (linked file index+1 of p)`: its new path (the file moves when saved) |
| `GetLinkedURLs` | `(s doc, s id) → as` | `linked URLs of p` |
| `AddLinkedURL` | `(s doc, s id, s url, b at_start) → ()` | `add url to beginning/end of linked URLs of p` |
| `RemoveLinkedURL` | `(s doc, s id, u index) → ()` | `remove (linked URL index+1 of p) from p` |
| `Show` | `(s doc, as ids) → ()` | `activate`, `selection of d`: select and show the entries (the search cleared if it hides them) |

**Import.** BibTeX entries keep their cite key (a key already used gets a temporary one,
`key-2`). An arXiv URL (`https://arxiv.org/abs/<id>`) is read as BibDesk reads it, from the
abstract page: eprint, title, author, abstract, year and month (or the journal reference and DOI
when the page has them), `url` and `bdsk-url-1` the PDF, `bdsk-url-2` the abstract page, a
temporary cite key `arXiv:<id>`; no PDF is downloaded. Source text that parses to nothing gives
an empty list. Calls are handled one at a time; an arXiv import (up to 30 s) doesn't block the
window, but other calls wait for it. If the caller has left the bus by then (its call timed
out), the import is dropped.

**Errors** are `io.github.pablosanjose.BibDeskLinux.Error.<Name>` with a message for people:
`NoSuchDocument`, `NoSuchPublication`, `NotWritable`, `Conflict`, `ImportFailed` (the network),
`Failed` (anything else).

**The default library** (Preferences › General › Default Library and Launch) is the `default_library` key
of `settings.json`, where other programs find it:
`~/.var/app/io.github.pablosanjose.BibDeskLinux/config/bibdesklinux/settings.json` for the
Flatpak (`~/.config/bibdesklinux/settings.json` from the source tree).

An example with `busctl` (link a PDF to a new entry and file it):

```
lib=~/Documents/biblio.bib
call() { busctl --user --json=short -- call io.github.pablosanjose.BibDeskLinux \
    /io/github/pablosanjose/BibDeskLinux io.github.pablosanjose.BibDeskLinux.Scripting "$@"; }
doc=$(call OpenDocument s "$lib" | jq -r '.data[0]')
id=$(call Import ss "$doc" 'https://arxiv.org/abs/2612.15749' | jq -r '.data[0][0]')
key=$(call GeneratedCiteKey ss "$doc" "$id" | jq -r '.data[0]')
call SetCiteKey sss "$doc" "$id" "$key"
call SetField ssss "$doc" "$id" Keywords "superconductivity, to read"
call AddLinkedFile sssb "$doc" "$id" ~/Downloads/paper.pdf true
call AutoFile ssu "$doc" "$id" 0
call Save s "$doc"
```

`tools/dbus_check.py SCRATCH COPY.bib [--flatpak] [--network] [--idle]` runs such calls on a
private bus (never the desktop's), starting the app by D-Bus activation.

## Not done (yet)

No import by DOI or arXiv id from the window (only
through Scripting); no file bookmarks for macOS
(BibDesk makes them); libraries must be UTF-8 (BibDesk's default).

## Development

The PDF preview uses Poppler (`gir1.2-poppler`, installed on most GNOME desktops) or, failing that,
pypdfium2. The Flatpak bundles pypdfium2 (a wheel with PDFium built in), because the GNOME runtime
has no Poppler.

- `python3 -m unittest discover -s tests`: the core (parser, writer, formats, groups, undo) and the
  scripting interface without D-Bus.
- `python3 tools/gui_check.py DIR`: drives the real app on `DIR/biblio.bib` (a copy) and checks
  what it writes; screenshots in `DIR`.
- `python3 tools/dbus_check.py SCRATCH COPY.bib [--flatpak]`: the scripting interface through
  `busctl`, on a private bus, the app started by D-Bus activation.
- `python3 tools/check_library.py COPY.bib --formats`: read-only checks against a real library
  (round trip, group blocks, how many cite keys and PDF names the formats reproduce).

See `PLAN.md` for the design and its stages.
