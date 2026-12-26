"""Read-only checks of a real BibDesk library (run it on a copy):

    python3 tools/check_library.py COPY.bib [--formats]

* every entry, written back the way this app writes entries, is byte for byte
  what BibDesk wrote;
* the static and smart group blocks, written back, are byte for byte BibDesk's;
* the smart groups evaluate;
* (--formats) the cite keys and PDF names the formats give, compared with the
  ones BibDesk made (entries whose key or file has the format's shape)."""
import os
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bibdesklinux import bibfile, formats, groups  # noqa: E402
from bibdesklinux.library import Library  # noqa: E402
from bibdesklinux.settings import Settings  # noqa: E402


def main(path: str, check_formats: bool) -> int:
    t = time.time()
    lib = Library(path, Settings(Path("/nonexistent/settings.json")))
    print(f"read {len(lib.entries)} entries, {len(lib.static)} static and {len(lib.smart)} smart groups "
          f"in {time.time() - t:.2f}s")
    bad = 0
    for e in lib.entries:
        if bibfile.format_entry(e.type, e.key, e.fields, lib.snap.newline) != e.item.text(lib.snap.text):
            bad += 1
            if bad <= 3:
                print("  differs:", e.key)
    print(f"entries rewritten byte for byte: {len(lib.entries) - bad}/{len(lib.entries)}")
    blk = next((b for b in lib.blocks if b.kind == groups.STATIC), None)
    if blk:
        same = groups.static_block(lib.static) == lib.snap.items[blk.n].text(lib.snap.text)
        print("static group block rewritten byte for byte:", same)
    blk = next((b for b in lib.blocks if b.kind == groups.SMART), None)
    if blk:
        same = groups.smart_block(lib.smart) == lib.snap.items[blk.n].text(lib.snap.text)
        print("smart group block rewritten byte for byte:", same)
    for g in lib.smart:
        print(f"smart group {g.name!r}: {len(lib.in_smart(g))} entries "
              f"({'; '.join(c.describe() for c in g.conditions)})")
    for g in lib.static[:3]:
        print(f"static group {g.name!r}: {len(g.keys)} keys, {len(lib.in_static(g))} entries found")
    dup = lib.duplicate_keys()
    print("duplicate cite keys:", len(dup), dup[:5])
    if not check_formats:
        return 0 if bad == 0 else 1
    # cite keys: does the format give back the entry's key?
    s = lib.settings
    ok = tried = 0
    misses = []
    for e in lib.entries:
        src = formats.Source(e.plain_fields(), e.key, "", lib.path)
        base, end, u = formats.parse(s["citekey_format"], src, formats.CITE_KEY, s.options())
        if u is None:
            continue
        tried += 1
        if formats.matches(e.key, base, end, u):
            ok += 1
        elif len(misses) < 12:
            misses.append((e.key, base + "…" + end))
    print(f"cite keys with the format's shape: {ok}/{tried}")
    for m in misses:
        print("   ", *m)
    # PDF names
    folder = lib.papers_folder()
    print("papers folder:", folder)
    ok = tried = 0
    misses = []
    for e in lib.entries:
        for f in e.files:
            if not f.relative_path:
                continue
            p = Path(lib.dir) / f.relative_path
            if p.parent != folder:
                continue
            tried += 1
            src = formats.Source(e.plain_fields(), e.key, str(p), lib.path)
            base, end, u = formats.parse(s["file_format"], src, formats.LOCAL_FILE, s.options())
            end += p.suffix
            if formats.matches(p.name, base, end, u):
                ok += 1
            elif len(misses) < 12:
                misses.append((p.name, base + "…" + end))
    print(f"PDF names with the format's shape: {ok}/{tried}")
    for m in misses:
        print("   ", *m)
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], "--formats" in sys.argv))
