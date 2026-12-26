# Handoff: BibDesk Linux (state as of 2026-12-26)

For whoever picks this up next, a developer or a Claude session. `README.md` describes the
features and how to install; `CLAUDE.md` gives the safety rules (read them first); `PLAN.md` holds
the compatibility contract, the stages and their state. This note says how things stand and what
is open.

## Why this app exists

Pablo keeps his bibliography in BibDesk on a Mac (`~/Documents/Sync/Bibliography/BibdeskPablo/
biblio.bib`, PDFs in `Bibdesk/` next to it), synced to Linux by Syncthing. On Linux he used JabRef
5.15, but saving from JabRef damages the library: it drops BibDesk's `@comment{BibDesk … Groups}`
blocks, adds `groups` fields and turns `bdsk-file-N` links into JabRef `file` fields (516 PDF links
lost in one trial). Alternatives were checked and rejected: GNOME Citations writes only entries
(losing @comment, @string, @preamble); KBibTeX, Zotero+BetterBibTeX and Ebib don't fit; BibDesk is
Cocoa and can't be ported. Making JabRef read-only through a Flatpak override works
(`flatpak override --user --filesystem=~/Documents/Sync/Bibliography:ro org.jabref.jabref`, tested
on a throwaway folder, **not applied**), but it gives no editing. So this app: a GTK4/libadwaita
Python app that edits the `.bib` file the way BibDesk writes it.

## State

- **Stages 1–5 done** (read, edit, groups, PDF filing, Flatpak packaging), plus undo, copy actions
  and keyword groups.
- **Scripting interface done (0.2.0):** D-Bus, after BibDesk's AppleScript dictionary, for
  arXiv-AI's digest (`~/Repositories/arXiv-AI/SPEC-for-BibDeskLinux.md`) and any other program.
  See "Scripting interface" below and README › Scripting. It includes stage 6's import by arXiv id
  (through the interface only, not yet from the window).
- **Tests, all on copies:** 66 unit tests (`python3 -m unittest discover -s tests`: the core, and
  the interface without D-Bus, with the digest's LINK script ported call for call);
  `tools/gui_check.py` (102 checks driving the real window), on the host and inside the Flatpak
  runtime. Run it with the desktop idle: with another window in use, "entry added from the
  clipboard" fails (Wayland gives the clipboard only to the focused window) and ends the run
  early, for lack of that entry; "reload keeps the scroll position" and "abstract at its size at
  once" fail now and then too, and did before the smart group editor (cause not looked into).
  Last full pass: 97/97 on the host on 2026-12-26, before the five "library gone/back" checks.
  Those pass on both, in runs that had the failures above;
  `tools/dbus_check.py` (35 checks through `busctl`, the app started by D-Bus
  activation on a private bus, including a live arXiv import and the 30 s idle quit) passed for the
  source tree and for the installed Flatpak on 2026-12-13 (not rerun since); `tools/check_library.py` (read-only, the only tool
  allowed on the real path) rewrites all 3,338 entries and the static and smart group blocks byte for byte.
- **Installed** on Pablo's Bazzite desktop as a user Flatpak (`io.github.pablosanjose.BibDeskLinux`,
  from the local user remote `bibdesklinux-local`, built by `flatpak/build.sh` without the SDK or
  flatpak-builder). Rebuild with `flatpak/build.sh`. **An instance started before the 0.2.0 install
  keeps the old code and owns the bus name: quit and restart the app before the digest calls it**
  (until then calls fail with `UnknownMethod`).
- **The real library has never been written by this app or its tests.**

## Scripting interface

The method list is the spec's, unchanged: same names, signatures and errors.

    ListDocuments () → as            OpenDocument (s path) → s       IsModified (s doc) → b
    WhyNotWritable (s doc) → s       Save (s doc)                    Revert (s doc)
    GetPublications (s doc, as fields) → aa{ss}                      GetField (s doc, s id, s name) → s
    SetField (s doc, s id, s name, s value)                          SetCiteKey (s doc, s id, s key)
    GeneratedCiteKey (s doc, s id) → s                               Import (s doc, s source) → as
    Delete (s doc, s id)             GetLinkedFiles (s doc, s id) → as
    AddLinkedFile (s doc, s id, s path, b at_start)                  AutoFile (s doc, s id, u index) → s
    GetLinkedURLs (s doc, s id) → as AddLinkedURL (s doc, s id, s url, b at_start)
    RemoveLinkedURL (s doc, s id, u index)                           Show (s doc, as ids)

Where the meaning differs from the spec, and why:

1. **`AutoFile` moves the file at `Save`, not at once.** It returns the final path at once
   (synchronously, as the spec wants) and reserves the name; `Save` moves the file as part of its
   one checked write, and moves it back if the write fails. Why: a file moved before the save is
   left orphaned (or, for a re-file, its link on disk broken) if the app is killed before `Save`,
   and Syncthing would copy the move to the Mac and then its undoing. Until `Save`,
   `GetLinkedFiles` gives the new path, where nothing is yet. For the digest: on a failed save the
   PDF is still in its staging folder.
2. **A value read is the file's text without the outer braces: a macro or number as written**
   (`journal = prb` reads `prb`, `month = dec` reads `dec`). The spec said both "as in the file"
   and "like `formats.Source.fields`", which expands macros; "as in the file" won, so that a value
   read and written back stays a macro.
3. **`SetField` writes as the editor does:** Unicode accents become TeX (TeX given is kept), braces
   are added, line breaks are kept, a month abbreviation becomes the month macro. Setting the value
   a field already has changes nothing (not modified, no `date-modified`). `cite key` and `type`
   are accepted as names. `bdsk-file-N`, `bdsk-url-N`, `date-added` and `date-modified` are
   refused (`Failed`): use the link methods.
4. **`Import` of BibTeX whose cite key is already used** gives a temporary key, `<key>-2`, instead
   of a duplicate key (which the writer refuses). An empty or invalid key gives `import`, `import-2`…
5. **The arXiv import is BibDesk's** (ported from `BDSKArxivParser.m`, which reads the abstract
   page's HTML, not the API). Besides the spec's fields it writes `doi`, `journal`, `volume` and
   `pages` when the page has a DOI or a journal reference (then `year` comes from the reference),
   and a third linked URL for the DOI, as BibDesk does. A URL with a version
   (`…/abs/2612.15749v2`) gives that version's PDF URL; the digest passes the bare id. The temporary
   cite key is `arXiv:<id>`. A page that isn't a paper (404) gives an empty list.
6. **An arXiv import whose caller has left the bus** by the time the page arrives (its busctl
   timed out) is dropped with `ImportFailed`, instead of leaving entries pending that nobody saves
   or reverts (they would answer "modified" to every later script).
7. **Conflicts at `Save`:** a field changed both here and on disk; an entry changed here and
   deleted on disk; and also **an entry deleted here that changed on disk** (deleting it would
   lose the Mac's change). Keywords changed on both sides are merged as sets, not a conflict.
8. **Ids:** a cite key renamed on the Mac looks like a deletion: the old id gives
   `NoSuchPublication`. Ids survive the app's own renames (editor or `SetCiteKey`).
9. **The default library:** `default_library` replaces the old `launch_file` key (an old settings
   file is converted). It is opened at launch when Preferences › Default Library and Launch says
   "open the default library" (the other choice restores the last session), and not when the app
   is started by D-Bus activation (no window then).
10. **Paths must be under the home folder** (the Flatpak's `/tmp` is private). The digest's staging
    folder, `data/bibdesk-staging` in its repository, is fine; a `DIGEST_DATA_DIR` outside home
    would not be.

What the digest should know besides:

- `busctl` prints only an error's message (`Call failed: <message>`), not its name; `gdbus`
  shows both. The messages are written to be shown as they are.
- `OpenDocument` opens a window (as BibDesk's `open`). `Show` presents the window; under Wayland,
  without an activation token, GNOME may only say "BibDesk Linux is ready".
- Pending changes belong to the document, not to a script: script B's `Save` saves what script A
  left pending. The digest's `modified` check at the start of each script and its lock cover this,
  as with BibDesk.
- `WhyNotWritable` and `Save` ask Syncthing's local API (up to 4 s, on the main loop, as the
  editor's saves do).

## The library's formats (read off the library, they are the defaults)

- Cite key `%a1:%c{Journal}0%y%u0`: the `0` keeps short words in the acronym ("Phys. Rev. B" →
  PRB). Reproduces 3,222 of 3,331 keys; the misses are imported or hand-edited.
- PDF name `%a1 %c{Journal}0 %Y%u0` with clean option 4 (ASCII). Matches all 90 PDFs filed in 2026
  and 2,663 of 2,898 overall (older ones follow older settings).

## Open, in order

1. **Check on the Mac (the one compatibility point not testable here).** Open in BibDesk a copy of
   the library edited by this app. A PDF linked from Linux carries only `relativePath`, no bookmark:
   it must open, and BibDesk should add the bookmark when it next saves the entry. Also compare
   the two format strings above with BibDesk › Settings.
2. **Pablo's first trial**, on a copy of `biblio.bib` first, then on the real one.
3. **The digest through the interface, for real:** restart the app (see State), set the default
   library in Preferences, and let the digest link a paper on a copy of the library first.
4. **Stage 6, the rest:** import by DOI, arXiv import from the window.

## Things learned the hard way

- The library's file is checked every 2 s, so an error found there must never open a dialog: with
  the file gone, one more dialog came every 2 s, the window went black under them and could not
  be closed. It is said in the banner (`Window._unreadable`), which goes when the file is back.
- Killing `flatpak run` (as `timeout` does) leaves the app running in its sandbox: after a test in
  the runtime, look for a leftover `gui_check.py` process before deleting its scratch folder.
- BibDesk's group blocks are reproduced byte for byte by Python's `plistlib` (XML, sorted keys);
  group names escape `%{}<>@` as `%25 %7B %7D %3C %3E %40`.
- BibDesk's `%u0` adds letters only when needed, `%uN` always adds N starting at `a`/`00`;
  uniqueness is case-insensitive. A key that already matches the format is kept.
- Mac file names come in NFD ("Pay´a"): normalize to NFC before display.
- After a save, GTK moved focus to a label being destroyed, which gave `gtk_widget_is_ancestor`
  criticals: `Details._focus_out()` moves focus to the list first.
- Test runs (`--screenshot`, `tools/gui_check.py`) set `Gio.ApplicationFlags.NON_UNIQUE`, so they
  never open a window in the app already running. Never isolate them with `dbus-run-session`: its
  private document portal unmounts the desktop's `/run/user/1000/doc` on exit, and then no Flatpak
  app starts (fix: `systemctl --user restart xdg-document-portal.service`).
- The side pane follows BibDesk: linked files (a PDF previewed one page at a time) and web links;
  the record opens in the editor on double-click or Enter (Ctrl+Shift+O opens the linked file).
- Never touch a list row's own widgets (cell, row) from a factory's `bind`: GTK may not have
  parented them yet, and a Python wrapper then frees them (a flood of `GTK_IS_WIDGET` criticals,
  millions of lines). The row stripes are set from an idle pass, repeated after the next paint
  because the list view moves rows during layout without notifying the cells.
- Speed (3,331 entries): window shown in ~0.6 s, sorts and searches ~0.05 s. What it took: the
  parser jumps from brace to brace with a regex; an `Entry` memoizes its values (it is a view of
  one snapshot, never changed); smart groups read a lazy `_GroupItem`; the search texts and column
  places are worked out in idle time after launch. Sorting is done in Python on the store
  (`Window._apply_sort`): GTK's sorters call Python once per comparison, even with a
  `NumericSorter` on a Python property (no key caching through the column view's sorter).
- A shrinkable `Gtk.Picture` has minimum height 0, and a scrolled window's viewport gives its
  child the minimum height: the details pane's viewport uses `ScrollablePolicy.NATURAL`, or the
  PDF preview's pages get no height.
- The GNOME 49 runtime has no Poppler typelib: the Flatpak bundles the pypdfium2 wheel
  (`flatpak/build.sh` and the manifest, pinned by sha256), unpacked into `/app/share/bibdesklinux`.
- `flatpak run --env=XDG_CONFIG_HOME=… --env=XDG_DATA_HOME=…` is ignored: Flatpak sets both to
  the app's own folders. A test of the installed Flatpak must set them inside the sandbox
  (`--command=/usr/bin/env APP XDG_CONFIG_HOME=… /app/bin/bibdesklinux`), as `tools/dbus_check.py`
  does after checking with `printenv`. One early run of that script missed this and wrote the real
  app's `settings.json` (recent, session) and three backups (of a scratch copy); both were repaired
  the same day.
- A D-Bus test never uses the desktop's session bus: there, activation would start the installed
  app with the user's settings, or reach the user's own window. `tools/dbus_check.py` starts a
  private `dbus-daemon` whose only service folder is in scratch (no standard service folders, so
  no document portal is activated: see `dbus-run-session` above), and checks that `busctl --user`
  reaches it before the first call.
- GTK 4.20 sets a list's height in steps after a refresh: the scroll position is put back while
  the adjustment changes, for half a second (`Window._keep_scroll`).
- Runtime differences: host GTK 4.24 / Adw 1.10, Flatpak runtime GNOME 49 has GTK 4.20 / Adw 1.8 /
  Python 3.13. Use nothing newer than the runtime.
