# BibDeskLinux: notes for Claude

The user's real library is `~/Documents/Sync/Bibliography/BibdeskPablo/biblio.bib` (synced with a
Mac running BibDesk by Syncthing; PDFs in `Bibdesk/` next to it). **Never write it, nor its PDF
folder, from a test or a script.** Work on copies in a scratch folder (with their own `Bibdesk/`
folder, never a link to the real one), with `XDG_CONFIG_HOME` and `XDG_DATA_HOME` pointing to
scratch too. `tools/check_library.py` only reads and may be run on the real path.

The compatibility contract in `PLAN.md` holds for every change:

- Surgical writes only (`bibfile.apply` + `bibfile.verify`); anything that touches other items is
  refused. Never rewrite the whole file from a model.
- Entries and group blocks are written byte for byte as BibDesk writes them. A change to the
  writer must keep `tools/check_library.py` at "N/N entries rewritten byte for byte" on a copy of
  the real library.
- Links are `bdsk-file-N` (base64 binary plist with `relativePath`), never JabRef's `file`.
- Behaviour copied from BibDesk is ported from its source (SourceForge SVN,
  `https://svn.code.sf.net/p/bibdesk/svn/trunk/bibdesk/`): `BDSKFormatParser.m` for formats,
  `BDSKCondition.m` for smart groups, `BibDocument.m` for how the file is written.

Runtime: the Flatpak uses org.gnome.Platform 49 (GTK 4.20, libadwaita 1.8, Python 3.13); the host
has newer versions. Run `tools/gui_check.py` inside the runtime too
(`flatpak run --filesystem=SCRATCH --filesystem=REPO:ro --command=python3
io.github.pablosanjose.BibDeskLinux REPO/tools/gui_check.py SCRATCH`).
