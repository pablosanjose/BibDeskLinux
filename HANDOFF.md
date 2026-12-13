# Handoff: BibDesk Linux (state as of 2026-12-13)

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
  and keyword groups. Stage 6 (import by arXiv id or DOI, smart-group editor, more preferences) not
  started.
- **Tests, all on copies:** 32 unit tests (`python3 -m unittest discover -s tests`);
  `tools/gui_check.py` drives the real window (22 checks) and passes on the host and inside the
  Flatpak runtime; `tools/check_library.py` (read-only, the only tool allowed on the real path)
  rewrites all 3,331 entries and the group block byte for byte.
- **Installed** on Pablo's Bazzite desktop as a user Flatpak (`io.github.pablosanjose.BibDeskLinux`,
  from the local user remote `bibdesklinux-local`, built by `flatpak/build.sh` without the SDK or
  flatpak-builder). Rebuild with `flatpak/build.sh`.
- **The real library has never been written by this app or its tests.** Its sha256 was
  `232a5929…7add` before and after the session.
- Pablo hasn't tried the app yet.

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
3. **Stage 6** if wanted.
4. **arXiv-AI's `biblinux` branch** still assumes JabRef as the Linux viewer (no digest writes
   while JabRef runs; README text). It could point to this app instead. Untouched; it is a separate
   repo and the app must stay independent of it.

## Things learned the hard way

- BibDesk's group blocks are reproduced byte for byte by Python's `plistlib` (XML, sorted keys);
  group names escape `%{}<>@` as `%25 %7B %7D %3C %3E %40`.
- BibDesk's `%u0` adds letters only when needed, `%uN` always adds N starting at `a`/`00`;
  uniqueness is case-insensitive. A key that already matches the format is kept.
- Mac file names come in NFD ("Pay´a"): normalize to NFC before display.
- After a save, GTK moved focus to a label being destroyed, which gave `gtk_widget_is_ancestor`
  criticals: `Details._focus_out()` moves focus to the list first.
- Runtime differences: host GTK 4.24 / Adw 1.10, Flatpak runtime GNOME 49 has GTK 4.20 / Adw 1.8 /
  Python 3.13. Use nothing newer than the runtime.
