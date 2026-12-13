"""The scripting interface without D-Bus (scripting.Document): every method,
changes pending until Save, Save after a change on disk (merged field by field),
conflicts and failed saves (pending changes discarded, files not moved), the
IsModified rules, and the arXiv import. All on copies in a temporary folder.

    python3 -m unittest discover -s tests"""
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_core import Base, bdsk_file  # noqa: E402  (sets XDG_* to a temporary folder)

from bibdesklinux import arxiv, bibfile, links  # noqa: E402
from bibdesklinux.library import Library  # noqa: E402
from bibdesklinux.scripting import Document, ScriptError  # noqa: E402
from bibdesklinux.settings import Settings, backups_dir  # noqa: E402


class DocBase(Base):
    def setUp(self):
        super().setUp()
        self.changes = 0
        self.doc = Document(self.lib, self._count)

    def _count(self):
        self.changes += 1

    def pid(self, key: str) -> str:
        return next(p["id"] for p in self.doc.publications([]) if p["cite key"] == key)

    def disk_edit(self, old: str, new: str):
        """A change made on the Mac (synced by renaming a new file over the library)."""
        t = self.text()
        assert old in t, old
        tmp = self.path.with_name(".syncthing.tmp")
        tmp.write_text(t.replace(old, new, 1), "utf-8")
        os.replace(tmp, self.path)

    def assert_error(self, name, fn, *a):
        with self.assertRaises(ScriptError) as cm:
            fn(*a)
        self.assertEqual(cm.exception.name, name, str(cm.exception))
        return str(cm.exception)


class TestReading(DocBase):
    def test_publications(self):
        pubs = self.doc.publications(["Journal", "eprint", "nothing"])
        self.assertEqual([p["cite key"] for p in pubs], ["Paya:PRB24", "Miao:26", "Weird:00"])
        paya = pubs[0]
        self.assertEqual(paya["type"], "article")
        self.assertEqual(paya["journal"], "prb")  # a macro as written
        self.assertEqual(paya["nothing"], "")
        self.assertEqual(pubs[1]["eprint"], "2601.00001")
        self.assertEqual(len({p["id"] for p in pubs}), 3)

    def test_get_field(self):
        pid = self.pid("Paya:PRB24")
        self.assertEqual(self.doc.get_field(pid, "Title"), '{Andreev} states in Sch{\\"o}n\'s model')
        self.assertEqual(self.doc.get_field(pid, "cite key"), "Paya:PRB24")
        self.assertEqual(self.doc.get_field(pid, "TYPE"), "article")
        self.assertEqual(self.doc.get_field(pid, "volume"), "")
        self.assertEqual(self.doc.get_field(self.pid("Weird:00"), "author"), "Odd Spacing")
        self.assert_error("NoSuchPublication", self.doc.get_field, "p999999", "title")

    def test_linked_files_and_urls(self):
        pid = self.pid("Paya:PRB24")
        self.assertEqual(self.doc.linked_files(pid), [str(self.dir / "Bibdesk" / "Paya PRB 2024.pdf")])
        self.assertEqual(self.doc.linked_urls(pid), ["https://doi.org/10.1103/x"])

    def test_ids_stable(self):
        pid = self.pid("Miao:26")
        # a change on disk to another entry, and a reload
        self.disk_edit("@book{Weird:00,", "@book{Weird:00b,")
        self.assertTrue(self.doc.refresh())
        self.assertEqual(self.pid("Miao:26"), pid)
        # a cite key changed through the interface, saved
        self.doc.set_cite_key(pid, "Miao:26x")
        self.doc.save()
        self.assertEqual(self.pid("Miao:26x"), pid)
        # a cite key changed by the app's editor (a Change)
        ch = self.lib.change()
        ch.set_key(self.lib.entry("Miao:26x"), "Miao:26y")
        ch.commit()
        self.assertEqual(self.pid("Miao:26y"), pid)
        # deleted on disk: the id is gone, and never given again
        t = self.text()
        a = t.index("@article{Miao:26y,")
        self.disk_edit(t[a:t.index("@book{", a)], "")
        self.doc.refresh()
        self.assert_error("NoSuchPublication", self.doc.get_field, pid, "title")
        self.assertNotIn(pid, [p["id"] for p in self.doc.publications([])])

    def test_never_stale(self):
        self.disk_edit("title = {A preprint}", "title = {A preprint, revised}")
        self.doc.refresh()  # (dbus.py calls it before each call)
        self.assertEqual(self.doc.get_field(self.pid("Miao:26"), "title"), "A preprint, revised")


class TestPending(DocBase):
    def test_set_field_pending_until_save(self):
        before = self.text()
        pid = self.pid("Miao:26")
        self.doc.set_field(pid, "Note", "Schön $\\alpha$ {B}ose")
        self.assertTrue(self.doc.modified())
        self.assertEqual(self.text(), before)  # nothing written yet
        self.assertEqual(self.doc.get_field(pid, "note"), 'Sch{\\"o}n $\\alpha$ {B}ose')
        self.doc.save()
        self.assertFalse(self.doc.modified())
        e = self.lib.entry("Miao:26")
        self.assertEqual(e.raw("note"), '{Sch{\\"o}n $\\alpha$ {B}ose}')
        self.assertNotEqual(e.raw("date-modified"), "{2026-12-12 11:46:59 +0100}")
        self.assert_only(before, self.text(), {"Miao:26"})
        self.assertTrue(list(backups_dir().glob("biblio-*.bib.gz")))

    def test_values_round_trip(self):
        pid = self.pid("Miao:26")
        for v, want in (("-starts with a dash", "-starts with a dash"), ('quotes "inside" it', 'quotes "inside" it'),
                        ('braces {kept} {\\"o}', 'braces {kept} {\\"o}'), ("Ölund, Kári", '{\\"O}lund, K{\\\'a}ri')):
            self.doc.set_field(pid, "note", v)
            self.doc.save()
            self.assertEqual(self.doc.get_field(pid, "note"), want)
            self.assertEqual(Library(str(self.path)).entry("Miao:26").raw("note"), "{" + want + "}")
        self.doc.set_field(pid, "abstract", "line one\nline two")
        self.doc.save()
        self.assertEqual(self.doc.get_field(pid, "abstract"), "line one\nline two")
        self.assert_error("Failed", self.doc.set_field, pid, "note", "unbalanced {")
        self.assert_error("Failed", self.doc.set_field, pid, "bdsk-file-1", "x")
        self.assert_error("Failed", self.doc.set_field, pid, "bad name", "x")
        self.assertFalse(self.doc.modified())

    def test_modified_rules(self):
        pid = self.pid("Miao:26")
        self.doc.set_field(pid, "title", "A preprint")  # the same value: no change
        self.doc.set_field(pid, "volume", "")           # removing a missing field: no change
        self.assertFalse(self.doc.modified())
        self.doc.set_field(pid, "volume", "3")
        self.doc.set_field(pid, "volume", "")           # back as it was: nothing pending
        self.assertFalse(self.doc.modified())
        # an edit written by the app (its editor) is not pending
        ch = self.lib.change()
        ch.set_text(self.lib.entry("Paya:PRB24"), "note", "from the editor")
        ch.commit()
        self.assertFalse(self.doc.modified())
        self.doc.set_field(pid, "volume", "3")
        self.assertTrue(self.doc.modified())
        self.doc.revert()
        self.assertFalse(self.doc.modified())
        self.assertEqual(self.doc.get_field(pid, "volume"), "")
        self.doc.save()  # nothing pending: nothing written, no error

    def test_editor_writes_only_its_own_change(self):
        pid = self.pid("Miao:26")
        self.doc.set_field(pid, "note", "pending")
        ch = self.lib.change()
        ch.set_text(self.lib.entry("Miao:26"), "volume", "7")
        ch.commit()
        self.assertNotIn("pending", self.text())
        self.assertTrue(self.doc.modified())
        self.doc.save()
        e = self.lib.entry("Miao:26")
        self.assertEqual((e.text("note"), e.text("volume")), ("pending", "7"))

    def test_type_and_month(self):
        pid = self.pid("Miao:26")
        self.doc.set_field(pid, "type", "Misc")
        self.doc.set_field(pid, "month", "Dec")
        self.doc.save()
        e = self.lib.entry("Miao:26")
        self.assertEqual((e.type, e.raw("month")), ("misc", "dec"))

    def test_unknown_fields_survive(self):
        self.disk_edit("eprint = {2601.00001},", "arxiv-ai = {San-Jose},\n\teprint = {2601.00001},")
        self.doc.refresh()
        pid = self.pid("Miao:26")
        self.assertEqual(self.doc.get_field(pid, "arXiv-AI"), "San-Jose")
        self.doc.set_field(pid, "keywords", "a, b")
        self.doc.add_linked_url(pid, "https://example.org", False)
        self.doc.set_cite_key(pid, "Miao:26z")
        self.doc.save()
        self.assertIn("\tarxiv-ai = {San-Jose},\n", self.text())


class TestSaveWithChangesOnDisk(DocBase):
    def test_other_field_merged(self):
        pid = self.pid("Miao:26")
        self.doc.set_field(pid, "note", "from the script")
        self.disk_edit("title = {A preprint}", "title = {A preprint from the Mac}")
        self.doc.save()
        e = self.lib.entry("Miao:26")
        self.assertEqual((e.text("title"), e.text("note")), ("A preprint from the Mac", "from the script"))

    def test_same_field_conflict(self):
        pid = self.pid("Miao:26")
        self.doc.set_field(pid, "title", "Title from the script")
        self.disk_edit("title = {A preprint}", "title = {Title from the Mac}")
        disk = self.text()
        msg = self.assert_error("Conflict", self.doc.save)
        self.assertIn("Miao:26: title", msg)
        self.assertFalse(self.doc.modified())  # a failed save never leaves the document modified
        self.assertEqual(self.text(), disk)
        self.assertEqual(self.doc.get_field(pid, "title"), "Title from the Mac")

    def test_keywords_merged_as_sets(self):
        pid = self.pid("Paya:PRB24")
        self.doc.set_field(pid, "keywords", "rhombohedral, digest")  # andreev removed, digest added
        self.disk_edit("keywords = {rhombohedral, andreev}", "keywords = {rhombohedral, andreev, mac}")
        self.doc.save()
        self.assertEqual(self.lib.entry("Paya:PRB24").keywords, ["rhombohedral", "mac", "digest"])

    def test_deleted_on_disk_conflict(self):
        pid = self.pid("Miao:26")
        self.doc.set_field(pid, "note", "x")
        t = self.text()
        a = t.index("@article{Miao:26,")
        self.disk_edit(t[a:t.index("@book{", a)], "")
        self.assert_error("Conflict", self.doc.save)
        self.assertIsNone(self.lib.entry("Miao:26"))  # not made again

    def test_delete_of_entry_changed_on_disk_refused(self):
        self.doc.delete(self.pid("Miao:26"))
        self.disk_edit("title = {A preprint}", "title = {A preprint (Mac)}")
        self.assert_error("Conflict", self.doc.save)
        self.assertIsNotNone(self.lib.entry("Miao:26"))

    def test_not_writable_discards(self):
        src = self.dir / "staging.pdf"
        src.write_bytes(b"%PDF-1.4 new")
        pid = self.pid("Miao:26")
        self.doc.add_linked_file(pid, str(src), True)
        filed = self.doc.auto_file(pid, 0)
        conflict = self.dir / "biblio.sync-conflict-20261212-111111-ABCDEFG.bib"
        conflict.write_text("x")
        self.assertIn("conflicting copy", self.doc.why_not_writable())
        before = self.text()
        msg = self.assert_error("NotWritable", self.doc.save)
        self.assertIn("conflicting copy", msg)
        self.assertFalse(self.doc.modified())
        self.assertEqual(self.text(), before)
        self.assertTrue(src.exists() and not os.path.exists(filed))
        conflict.unlink()
        self.assertEqual(self.doc.why_not_writable(), "")

    def test_write_fails_files_moved_back(self):
        src = self.dir / "staging.pdf"
        src.write_bytes(b"%PDF-1.4 new")
        pid = self.pid("Miao:26")
        self.doc.add_linked_file(pid, str(src), True)
        filed = self.doc.auto_file(pid, 0)
        # the write itself refused: the file changed between the last look and the swap
        from bibdesklinux import bibfile as bf
        real = bf.write

        def racing(snap, text, backups):
            Path(snap.path).write_text(snap.text + "\n% changed by someone\n", "utf-8")
            return real(snap, text, backups)
        bf.write = racing
        try:
            self.assertRaises(ScriptError, self.doc.save)
        finally:
            bf.write = real
        self.assertFalse(self.doc.modified())
        self.assertTrue(src.exists() and not os.path.exists(filed))


class TestImportAndKeys(DocBase):
    def test_import_bibtex(self):
        ids = self.doc.import_bibtex("@article{Zed:99, author = {Zed, Alice}, title = {Paper},"
                                     " journal = {Phys. Rev. B}, year = {1999}}\n@misc{Paya:PRB24, title = {dup}}")
        self.assertEqual(len(ids), 2)
        self.assertEqual(self.doc.get_field(ids[0], "cite key"), "Zed:99")
        self.assertEqual(self.doc.get_field(ids[1], "cite key"), "Paya:PRB24-2")  # taken: a temporary key
        self.assertEqual(self.doc.import_bibtex("no bibtex here"), [])
        self.assertEqual(self.doc.import_bibtex("@article{broken, title = {x"), [])
        self.doc.save()
        self.assertEqual(self.pid("Zed:99"), ids[0])
        self.assertIsNotNone(self.lib.entry("Zed:99").raw("date-added"))

    def test_generated_cite_key(self):
        ids = self.doc.import_bibtex("@article{tmp, author = {Paya, Carlos}, journal = {Phys. Rev. B},"
                                     " year = {2024}}")
        key = self.doc.generated_cite_key(ids[0])
        self.assertEqual(key, "Paya:PRB24a")  # Paya:PRB24 is taken
        self.doc.set_cite_key(ids[0], key)
        ids2 = self.doc.import_bibtex("@article{tmp2, author = {Paya, Carlos}, journal = {Phys. Rev. B},"
                                      " year = {2024}}")
        self.assertEqual(self.doc.generated_cite_key(ids2[0]), "Paya:PRB24b")  # pending keys count
        self.assertEqual(self.doc.generated_cite_key(self.pid("Paya:PRB24")), "Paya:PRB24")  # kept
        self.assert_error("Failed", self.doc.set_cite_key, ids2[0], "paya:prb24A")
        self.assert_error("Failed", self.doc.set_cite_key, ids2[0], "has space")
        self.assertEqual(self.text().count("Paya:PRB24a"), 0)

    def test_cite_key_follows_static_groups(self):
        pid = self.pid("Paya:PRB24")
        self.doc.set_cite_key(pid, "Paya:PRB24x")
        self.doc.save()
        self.assertIn("Paya:PRB24x", self.lib.static_group("_MINE_").keys)
        self.assertNotIn("Paya:PRB24", self.lib.static_group("_MINE_").keys)

    def test_delete(self):
        before = self.text()
        pid = self.pid("Paya:PRB24")
        self.doc.delete(pid)
        self.assertNotIn("Paya:PRB24", [p["cite key"] for p in self.doc.publications([])])
        self.assert_error("NoSuchPublication", self.doc.get_field, pid, "title")
        self.doc.save()
        self.assertIsNone(self.lib.entry("Paya:PRB24"))
        self.assertTrue((self.dir / "Bibdesk" / "Paya PRB 2024.pdf").exists())  # files stay
        self.assert_only(before, self.text(), {"Paya:PRB24"}, allow_groups=True)
        new = self.doc.import_bibtex("@misc{gone, title = {x}}")[0]
        self.doc.delete(new)
        self.assertFalse(self.doc.modified())

    def test_urls(self):
        pid = self.pid("Paya:PRB24")
        self.doc.add_linked_url(pid, "https://first.org", True)
        self.doc.add_linked_url(pid, "https://last.org", False)
        self.assertEqual(self.doc.linked_urls(pid), ["https://first.org", "https://doi.org/10.1103/x",
                                                     "https://last.org"])
        self.doc.remove_linked_url(pid, 1)
        self.assert_error("Failed", self.doc.remove_linked_url, pid, 5)
        self.doc.save()
        e = self.lib.entry("Paya:PRB24")
        self.assertEqual(e.urls, ["https://first.org", "https://last.org"])
        self.assertEqual([f.name for f in e.fields][-3:], ["bdsk-file-1", "bdsk-url-1", "bdsk-url-2"])


class TestFiles(DocBase):
    def test_add_and_autofile(self):
        src = self.dir / "staging" / "download.pdf"
        src.parent.mkdir()
        src.write_bytes(b"%PDF-1.4 new")
        pid = self.pid("Miao:26")
        self.doc.add_linked_file(pid, str(src), True)
        self.doc.add_linked_file(pid, str(src), True)  # already linked: once
        self.assertEqual(self.doc.linked_files(pid), [str(src)])
        filed = self.doc.auto_file(pid, 0)
        self.assertEqual(filed, str(self.dir / "Bibdesk" / "Miao  2026.pdf"))
        self.assertTrue(src.exists() and not os.path.exists(filed))  # moved when saved
        self.assertEqual(self.doc.linked_files(pid), [filed])
        self.assertEqual(self.doc.auto_file(pid, 0), filed)  # again: the same
        # a second file with the same AutoFile name gets the next one, reserved
        other = self.doc.import_bibtex("@article{Miao:x, author = {Miao, W.}, year = {2026}}")[0]
        src2 = self.dir / "staging" / "two.pdf"
        src2.write_bytes(b"%PDF-1.4 two")
        self.doc.add_linked_file(other, str(src2), False)
        filed2 = self.doc.auto_file(other, 0)
        self.assertEqual(os.path.basename(filed2), "Miao  2026a.pdf")
        self.doc.save()
        self.assertTrue(os.path.exists(filed) and os.path.exists(filed2) and not src.exists())
        e = self.lib.entry("Miao:26")
        self.assertEqual(e.files[0].relative_path, "Bibdesk/Miao  2026.pdf")
        self.assertFalse(e.files[0].has_bookmark)

    def test_revert_moves_nothing(self):
        src = self.dir / "download.pdf"
        src.write_bytes(b"%PDF-1.4 new")
        pid = self.pid("Miao:26")
        self.doc.add_linked_file(pid, str(src), False)
        self.doc.auto_file(pid, 0)
        self.doc.revert()
        self.assertTrue(src.exists())
        self.assertEqual(self.doc.linked_files(pid), [])
        self.assert_error("Failed", self.doc.add_linked_file, pid, str(self.dir / "nope.pdf"), False)
        self.assert_error("Failed", self.doc.auto_file, pid, 0)

    def test_refile_and_missing(self):
        pid = self.pid("Paya:PRB24")
        self.doc.set_field(pid, "year", "2025")
        new = self.doc.auto_file(pid, 0)
        self.assertEqual(os.path.basename(new), "Paya PRB 2025.pdf")
        self.doc.save()
        self.assertTrue(os.path.exists(new))
        self.assertEqual(self.doc.linked_files(pid), [new])
        os.unlink(new)
        self.assertEqual(self.doc.linked_files(pid), [new])  # missing files are listed too
        self.assert_error("Failed", self.doc.auto_file, pid, 0)


ABS = """<!DOCTYPE html><html><head><title>x</title></head><body><main><div id="content">
<div id="abs-outer"><div class="leftcolumn"><div id="content-inner"><div id="abs">
<h1 class="title mathjax"><span class="descriptor">Title:</span>Andreev states in $\\pi$-junctions of Sch&ouml;n's
  wires</h1>
<div class="authors"><span class="descriptor">Authors:</span><a href="/a/1">J&ouml;rg M&uuml;ller</a>,
 <a href="/a/2">Alice Zed</a></div>
<blockquote class="abstract mathjax"><span class="descriptor">Abstract:</span>We study $T_c$ in
 a ring of flux $\\Phi$ &amp; more.</blockquote>
<div class="metatable"><table>
<tr><td class="tablecell label">Cite as:</td><td class="tablecell arxivid"><span class="arxivid">
<a href="https://arxiv.org/abs/2612.01234">arXiv:2612.01234</a> [cond-mat.mes-hall]</span></td></tr>
</table></div></div></div></div>
<div class="extra-services"><div class="full-text"><ul><li><a href="/pdf/2612.01234" class="abs-button">View PDF</a>
</li></ul></div></div></div></div></main></body></html>"""


class TestArxiv(DocBase):
    def test_abs_url(self):
        self.assertEqual(arxiv.abs_url("https://arxiv.org/abs/2612.01234v3"), "https://arxiv.org/abs/2612.01234v3")
        self.assertEqual(arxiv.abs_url(" http://arxiv.org/abs/cond-mat/0101001 "),
                         "https://arxiv.org/abs/cond-mat/0101001")
        self.assertIsNone(arxiv.abs_url("@article{x, title = {https://arxiv.org/abs/2612.01234}}"))
        self.assertIsNone(arxiv.abs_url("https://example.org/abs/2612.01234"))

    def test_parse_and_import(self):
        parsed = arxiv.parse(ABS, "https://arxiv.org/abs/2612.01234")
        ids = self.doc.import_arxiv(parsed)
        self.assertEqual(len(ids), 1)
        g = lambda n: self.doc.get_field(ids[0], n)  # noqa: E731
        self.assertEqual(g("cite key"), "arXiv:2612.01234")
        self.assertEqual(g("author"), 'J{\\"o}rg M{\\"u}ller and Alice Zed')
        self.assertEqual(g("title"), "Andreev states in $\\pi$-junctions of Sch{\\\"o}n's wires")
        self.assertEqual(g("abstract"), "We study $T_c$ in a ring of flux $\\Phi$ & more.")
        self.assertEqual((g("eprint"), g("year"), g("month")), ("2612.01234", "2026", "12"))
        self.assertEqual(g("url"), "https://arxiv.org/pdf/2612.01234.pdf")
        self.assertEqual(self.doc.linked_urls(ids[0]), ["https://arxiv.org/pdf/2612.01234.pdf",
                                                         "https://arxiv.org/abs/2612.01234"])
        self.assertEqual(arxiv.parse("<html><body>Not found</body></html>", "https://arxiv.org/abs/1"), [])
        self.doc.save()
        e = self.lib.entry("arXiv:2612.01234")
        self.assertEqual([f.name for f in e.fields],
                         ["abstract", "author", "date-added", "date-modified", "eprint", "month", "title", "url",
                          "year", "bdsk-url-1", "bdsk-url-2"])
        self.assertEqual(e.type, "article")


class TestLinkScript(DocBase):
    """The digest's LINK AppleScript (arXiv-AI, bibdesk_scripts.py), call for call:
    import, generated cite key, a field, keywords, attach and AutoFile, save."""

    def link(self, bibtex, who, kw, pdf):
        d = self.doc
        assert not d.modified()
        try:
            ids = d.import_bibtex(bibtex)  # import d from bibtex
            if not ids:
                return "noparse"
            p = ids[0]
            d.set_cite_key(p, d.generated_cite_key(p))  # set cite key of p to generated cite key of p
            d.set_field(p, "arXiv-AI", who)               # set value of field "arXiv-AI" of p to who
            cur = d.get_field(p, "Keywords")              # set keywords of p to cur & ", " & kw
            d.set_field(p, "Keywords", kw if cur == "" else cur + ", " + kw)
            filed = ""
            if not d.linked_files(p):                     # attach: add pdf to beginning of linked files
                d.add_linked_file(p, pdf, True)
                filed = d.auto_file(p, 0)                 # auto file (linked file 1 of p)
            d.save()                                      # save d
            return f"added\t{d.get_field(p, 'cite key')}\t{filed}"
        except ScriptError:
            if d.modified():
                d.revert()
            raise

    def test_link(self):
        before = self.text()
        pdf = self.dir / "staging.pdf"
        pdf.write_bytes(b"%PDF-1.4 preprint")
        out = self.link("@article{2612.00002, author = {S{\\'a}nchez, Ana}, title = {Rings},"
                        " eprint = {2612.00002}, year = {2026}, keywords = {rings}}", "San-Jose", "digest", str(pdf))
        self.assertEqual(out, f"added\tSanchez:26\t{self.dir / 'Bibdesk' / 'Sanchez  2026.pdf'}")
        e = self.lib.entry("Sanchez:26")
        self.assertEqual(e.text("arxiv-ai"), "San-Jose")
        self.assertEqual(e.keywords, ["rings", "digest"])
        self.assertEqual(e.files[0].relative_path, "Bibdesk/Sanchez  2026.pdf")
        self.assertFalse(pdf.exists())
        bibfile.verify(before, bibfile.parse(before), self.text(),
                       [bibfile.Edit(None, e.item.text(self.text()))])  # one entry added, nothing else
        self.assertEqual(self.link("not bibtex", "San-Jose", "", ""), "noparse")


class TestSettings(unittest.TestCase):
    def test_default_library_key(self):
        import tempfile
        d = Path(tempfile.mkdtemp())
        (d / "settings.json").write_text(json.dumps({"launch": "file", "launch_file": "/x/old.bib"}))
        s = Settings(d / "settings.json")
        self.assertEqual(s["default_library"], "/x/old.bib")
        s.save()
        saved = json.loads((d / "settings.json").read_text())
        self.assertEqual(saved["default_library"], "/x/old.bib")
        self.assertNotIn("launch_file", saved)


if __name__ == "__main__":
    unittest.main()
