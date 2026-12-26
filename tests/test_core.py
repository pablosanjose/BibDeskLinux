"""The core (no GUI): the library must never be damaged. Every other item stays
byte for byte, groups follow cite keys, nothing is written while it isn't safe,
and a file that changed meanwhile is never overwritten.

    python3 -m unittest discover -s tests"""
import base64
import gzip
import os
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix="bibdesklinux-test-")
os.environ["XDG_CONFIG_HOME"] = os.path.join(TMP, "config")  # never the user's settings or backups
os.environ["XDG_DATA_HOME"] = os.path.join(TMP, "data")
os.environ["XDG_STATE_HOME"] = os.path.join(TMP, "state")   # no Syncthing config: no Syncthing check

from bibdesklinux import bibfile, formats, groups, links, safety, tex  # noqa: E402
from bibdesklinux.library import Library, LibraryError, encode_value  # noqa: E402
from bibdesklinux.names import parse_name  # noqa: E402
from bibdesklinux.settings import Settings, backups_dir  # noqa: E402


def bdsk_file(rel: str, bookmark: bool = True) -> str:
    d = {"relativePath": rel}
    if bookmark:
        d["bookmark"] = b"mac"
    return base64.b64encode(plistlib.dumps(d, fmt=plistlib.FMT_BINARY)).decode()


STATIC = groups.static_block([groups.StaticGroup("_MINE_", ["Paya:PRB24", "Miao:26"]),
                              groups.StaticGroup("2. Andreev {spin}", ["Paya:PRB24"])])
SMART = """@comment{BibDesk Smart Groups{
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<array>
	<dict>
		<key>conditions</key>
		<array>
			<dict>
				<key>comparison</key>
				<integer>2</integer>
				<key>key</key>
				<string>Keywords</string>
				<key>value</key>
				<string>rhombohedral</string>
				<key>version</key>
				<string>1</string>
			</dict>
		</array>
		<key>conjunction</key>
		<integer>0</integer>
		<key>group name</key>
		<string>rhombohedral</string>
	</dict>
</array>
</plist>
}}"""

LIB = f"""%% This BibTeX bibliography file was created using BibDesk.
%% https://bibdesk.sourceforge.io/

%% Created for Pablo San-Jose at 2026-12-12 11:56:54 +0100


%% Saved with string encoding Unicode (UTF-8)


@string{{prb = {{Phys. Rev. B}}}}



@article{{Paya:PRB24,
	author = {{Pay{{\\'a}}, Carlos and San-Jose, Pablo}},
	date-added = {{2024-05-01 10:00:00 +0200}},
	date-modified = {{2024-05-01 10:00:00 +0200}},
	journal = prb,
	keywords = {{rhombohedral, andreev}},
	month = apr,
	title = {{{{Andreev}} states in Sch{{\\"o}}n's model}},
	year = {{2024}},
	bdsk-file-1 = {{{bdsk_file('Bibdesk/Paya PRB 2024.pdf')}}},
	bdsk-url-1 = {{https://doi.org/10.1103/x}}}}

@article{{Miao:26,
	author = {{Miao, W. and van Heck, Bernard}},
	date-added = {{2026-12-12 11:46:58 +0100}},
	date-modified = {{2026-12-12 11:46:59 +0100}},
	eprint = {{2601.00001}},
	title = {{A preprint}},
	year = {{2026}}}}

@book{{Weird:00,
   Author="Odd Spacing",  title = {{Kept as written}} }}

{STATIC}

{SMART}
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=TMP))
        (self.dir / "Bibdesk").mkdir()
        (self.dir / "Bibdesk" / "Paya PRB 2024.pdf").write_bytes(b"%PDF-1.4 paya")
        self.path = self.dir / "biblio.bib"
        self.path.write_text(LIB, "utf-8")
        self.settings = Settings(self.dir / "settings.json")
        self.lib = Library(str(self.path), self.settings)

    def text(self) -> str:
        return self.path.read_text("utf-8")

    def assert_only(self, before: str, after: str, changed_keys=(), allow_groups=False):
        """Every item of `before` not named is in `after`, byte for byte, in order."""
        a = bibfile.parse(before)
        b = {i.text(after) for i in bibfile.parse(after)}
        for it in a:
            if it.kind == "entry" and it.key in changed_keys:
                continue
            if allow_groups and it.kind == "comment" and groups.block_kind(it.text(before)):
                continue
            self.assertIn(it.text(before), b, f"item changed: {it.text(before)[:60]}")
        self.assertEqual(before[:a[0].start], after[:bibfile.parse(after)[0].start])


class TestRead(Base):
    def test_round_trip(self):
        for e in self.lib.entries:
            if e.key == "Weird:00":
                continue
            self.assertEqual(bibfile.format_entry(e.type, e.key, e.fields), e.item.text(self.lib.snap.text))

    def test_values(self):
        e = self.lib.entry("Paya:PRB24")
        self.assertEqual(e.value("journal"), "Phys. Rev. B")
        self.assertEqual(e.value("month"), "April")
        self.assertEqual(e.text("title"), "{Andreev} states in Schön's model")
        self.assertEqual(e.title, "Andreev states in Schön's model")
        self.assertEqual(e.authors_short(), "Payá, San-Jose")
        self.assertEqual(e.keywords, ["rhombohedral", "andreev"])
        self.assertTrue(e.is_macro("journal"))
        self.assertEqual(e.files[0].relative_path, "Bibdesk/Paya PRB 2024.pdf")
        self.assertTrue(e.files[0].has_bookmark)
        self.assertEqual(e.urls, ["https://doi.org/10.1103/x"])

    def test_groups(self):
        self.assertEqual([g.name for g in self.lib.static], ["_MINE_", "2. Andreev {spin}"])
        self.assertEqual([e.key for e in self.lib.in_static(self.lib.static[0])], ["Paya:PRB24", "Miao:26"])
        self.assertEqual([e.key for e in self.lib.in_smart(self.lib.smart[0])], ["Paya:PRB24"])
        self.assertIn("2. Andreev %7Bspin%7D", self.text())

    def test_search(self):
        self.assertIn("schon", self.lib.entry("Paya:PRB24").search_text())


class TestChange(Base):
    def test_edit_one_field(self):
        before = self.text()
        e = self.lib.entry("Miao:26")
        ch = self.lib.change()
        ch.set_text(e, "title", "Superconductivity in Möbius strips")
        ch.set_text(e, "journal", "Phys. Rev. Lett.")
        ch.commit()
        after = self.text()
        self.assert_only(before, after, ["Miao:26"])
        e = self.lib.entry("Miao:26")
        self.assertEqual(e.raw("title"), '{Superconductivity in M{\\"o}bius strips}')
        self.assertEqual([f.name for f in e.fields],
                         ["author", "date-added", "date-modified", "eprint", "journal", "title", "year"])
        self.assertNotEqual(e.raw("date-modified"), "{2026-12-12 11:46:59 +0100}")
        self.assertEqual(len(list(backups_dir().glob("biblio-*.bib.gz"))) >= 1, True)

    def test_backup_is_the_old_file(self):
        ch = self.lib.change()
        ch.set_text(self.lib.entry("Miao:26"), "note", "x")
        before = self.text()
        ch.commit()
        newest = sorted(backups_dir().glob("biblio-*.bib.gz"))[-1]
        self.assertEqual(gzip.open(newest).read().decode(), before)

    def test_unchanged_macros_kept(self):
        e = self.lib.entry("Paya:PRB24")
        ch = self.lib.change()
        ch.set_keywords(e, ["rhombohedral", "andreev", "Majorana"])
        ch.commit()
        e = self.lib.entry("Paya:PRB24")
        self.assertEqual(e.raw("journal"), "prb")
        self.assertEqual(e.raw("month"), "apr")
        self.assertEqual(e.raw("keywords"), "{rhombohedral, andreev, Majorana}")
        self.assertEqual(e.raw("bdsk-file-1"), "{" + bdsk_file("Bibdesk/Paya PRB 2024.pdf") + "}")

    def test_encode_value(self):
        self.assertEqual(encode_value("month", "may", "apr"), "may")
        self.assertEqual(encode_value("journal", "prb", "prl", {"prb": "Phys. Rev. B"}), "prb")
        self.assertEqual(encode_value("journal", "Nature Physics", "prb"), "{Nature Physics}")
        self.assertEqual(encode_value("url", "https://x.org/é", None), "{https://x.org/é}")
        self.assertEqual(encode_value("abstract", "Line one\nline  two", None), "{Line one\nline two}")
        with self.assertRaises(Exception):
            encode_value("title", "broken { brace", None)

    def test_rename_key_follows_groups(self):
        before = self.text()
        ch = self.lib.change()
        ch.set_key(self.lib.entry("Paya:PRB24"), "Paya:PRB24x")
        ch.commit()
        after = self.text()
        self.assert_only(before, after, ["Paya:PRB24"], allow_groups=True)
        self.assertEqual(self.lib.static[0].keys, ["Paya:PRB24x", "Miao:26"])
        self.assertEqual(self.lib.static[1].keys, ["Paya:PRB24x"])
        self.assertEqual(self.lib.static[1].name, "2. Andreev {spin}")
        self.assertIn(SMART, after)

    def test_key_taken(self):
        ch = self.lib.change()
        with self.assertRaises(LibraryError):
            ch.set_key(self.lib.entry("Paya:PRB24"), "miao:26")
        with self.assertRaises(LibraryError):
            ch.set_key(self.lib.entry("Paya:PRB24"), "has space")

    def test_add_entry(self):
        before = self.text()
        ch = self.lib.change()
        key = ch.add("article", [bibfile.Field("author", "{Dom{\\'\\i}nguez, Fernando}"),
                                 bibfile.Field("journal", "{Physical Review B}"),
                                 bibfile.Field("title", "{New}"), bibfile.Field("year", "{2026}")])
        ch.commit()
        self.assertEqual(key, "Dominguez:PRB26")
        after = self.text()
        self.assert_only(before, after)
        first = [i for i in bibfile.parse(after) if i.kind == "entry"][0]
        self.assertEqual(first.key, "Dominguez:PRB26")  # new entries go first, as BibDesk does
        self.assertIn("\n\n\n@article{Dominguez:PRB26,\n\tauthor = ", after)
        # the same key again gets BibDesk's unique letter
        ch = self.lib.change()
        key2 = ch.add("article", [bibfile.Field("author", "{Dominguez, F.}"),
                                  bibfile.Field("journal", "{Phys. Rev. B}"), bibfile.Field("year", "{2026}")])
        self.assertEqual(key2, "Dominguez:PRB26a")

    def test_delete_entry(self):
        before = self.text()
        ch = self.lib.change()
        ch.delete(self.lib.entry("Miao:26"))
        ch.commit()
        after = self.text()
        self.assertNotIn("Miao:26,", after)
        self.assert_only(before, after, ["Miao:26"], allow_groups=True)
        self.assertEqual(self.lib.static[0].keys, ["Paya:PRB24"])

    def test_groups_change(self):
        before = self.text()
        ch = self.lib.change()
        ch.new_group("New <one>")
        ch.add_to_group("New <one>", ["Miao:26", "Weird:00"])
        ch.remove_from_group("_MINE_", ["Miao:26"])
        ch.rename_group("_MINE_", "Mine")
        ch.commit()
        after = self.text()
        self.assert_only(before, after, allow_groups=True)
        self.assertEqual([(g.name, g.keys) for g in self.lib.static],
                         [("Mine", ["Paya:PRB24"]), ("2. Andreev {spin}", ["Paya:PRB24"]),
                          ("New <one>", ["Miao:26", "Weird:00"])])
        self.assertIn("New %3Cone%3E", after)
        # all static groups deleted: the block goes, the smart one stays
        ch = self.lib.change()
        for g in list(self.lib.static):
            ch.delete_group(g.name)
        ch.commit()
        self.assertNotIn("Static Groups", self.text())
        self.assertIn(SMART, self.text())
        # a first static group in a library without the block: before the smart block
        ch = self.lib.change()
        ch.new_group("Fresh")
        ch.add_to_group("Fresh", ["Miao:26"])
        ch.commit()
        t = self.text()
        self.assertLess(t.index("Static Groups"), t.index("Smart Groups"))
        self.assertEqual(self.lib.static[0].keys, ["Miao:26"])

    def test_smart_groups_change(self):
        before = self.text()
        self.assertEqual(groups.smart_block(self.lib.smart), SMART)  # BibDesk's block, written back
        ch = self.lib.change()
        ch.set_smart_group(None, groups.SmartGroup("Recent {new}", 1, [
            groups.Condition("Date-Added", groups.IN_LAST, "2 2"),
            groups.Condition("Title", groups.CONTAIN, "50% <b>")]))
        ch.commit()
        after = self.text()
        self.assert_only(before, after, allow_groups=True)
        self.assertIn(STATIC, after)
        self.assertEqual([g.name for g in self.lib.smart], ["rhombohedral", "Recent {new}"])
        g = self.lib.smart[1]
        self.assertEqual((g.conjunction, [(c.key, c.comparison, c.value) for c in g.conditions]),
                         (1, [("Date-Added", groups.IN_LAST, "2 2"), ("Title", groups.CONTAIN, "50% <b>")]))
        self.assertIn("<string>Recent %7Bnew%7D</string>", after)
        self.assertIn("<string>50%25 %3Cb%3E</string>", after)
        # a name taken is refused; editing replaces the group in its place
        ch = self.lib.change()
        with self.assertRaises(LibraryError):
            ch.set_smart_group(None, groups.SmartGroup("rhombohedral", 0, []))
        ch.set_smart_group("rhombohedral", groups.SmartGroup("Rhombo", 0, [
            groups.Condition("Keywords", groups.CONTAIN_GROUP, "rhombohedral")]))
        ch.commit()
        self.assertEqual([g.name for g in self.lib.smart], ["Rhombo", "Recent {new}"])
        # all smart groups deleted: the block goes, the static one stays
        ch = self.lib.change()
        ch.delete_smart_group("Rhombo")
        ch.delete_smart_group("Recent {new}")
        ch.commit()
        self.assertNotIn("Smart Groups", self.text())
        self.assertIn(STATIC, self.text())
        # a first smart group: after the static block, as BibDesk writes them
        ch = self.lib.change()
        ch.set_smart_group(None, groups.SmartGroup("PDFs", 0, [groups.Condition("Local File", 2, "0")]))
        ch.commit()
        t = self.text()
        self.assertLess(t.index("Static Groups"), t.index("Smart Groups"))
        self.assertIn(STATIC + "\n\n@comment{BibDesk Smart Groups{", t)
        self.assertEqual(len(self.lib.in_smart(self.lib.smart[0])),
                         sum(1 for e in self.lib.entries if e.files))

    def test_refused_when_file_changed(self):
        ch = self.lib.change()
        ch.set_text(self.lib.entry("Miao:26"), "note", "mine")
        self.path.write_text(LIB.replace("A preprint", "Changed on the Mac"), "utf-8")
        with self.assertRaises(LibraryError):
            ch.commit()
        self.assertIn("Changed on the Mac", self.text())
        self.assertTrue(self.lib.changed_on_disk())

    def test_refused_with_conflict_copy(self):
        (self.dir / "biblio.sync-conflict-20261212-120000-ABCDEFG.bib").write_text("x")
        ch = self.lib.change()
        ch.set_text(self.lib.entry("Miao:26"), "note", "mine")
        with self.assertRaises(LibraryError) as cm:
            ch.commit()
        self.assertIn("conflicting copy", str(cm.exception))
        self.assertEqual(self.text(), LIB)

    def test_file_ops_rolled_back(self):
        src = self.dir / "download.pdf"
        src.write_bytes(b"%PDF")
        dst = self.dir / "Bibdesk" / "Miao  2026.pdf"
        ch = self.lib.change()
        e = self.lib.entry("Miao:26")
        ch.copy_file(str(src), str(dst), move=True)
        ch.set_raw(e, {"bdsk-file-1": links.encode_file("Bibdesk/Miao  2026.pdf")})
        self.path.write_text(LIB + "\n", "utf-8")  # changed meanwhile: the write is refused
        with self.assertRaises(LibraryError):
            ch.commit()
        self.assertTrue(src.exists())
        self.assertFalse(dst.exists())

    def test_undo(self):
        ch = self.lib.change()
        ch.set_text(self.lib.entry("Miao:26"), "note", "x")
        ch.commit()
        ch = self.lib.change()
        ch.set_key(self.lib.entry("Paya:PRB24"), "Paya:X")
        ch.commit()
        self.lib.undo()
        self.assertIsNotNone(self.lib.entry("Paya:PRB24"))
        self.assertEqual(self.lib.static[0].keys, ["Paya:PRB24", "Miao:26"])
        self.lib.undo()
        self.assertEqual(self.text(), LIB)
        with self.assertRaises(LibraryError):
            self.lib.undo()

    def test_undo_refused_after_a_change_elsewhere(self):
        ch = self.lib.change()
        ch.set_text(self.lib.entry("Miao:26"), "note", "x")
        ch.commit()
        changed = self.text().replace("A preprint", "From the Mac")
        self.path.write_text(changed, "utf-8")
        with self.assertRaises(LibraryError):
            self.lib.undo()
        self.assertEqual(self.text(), changed)

    def test_undo_moves_file_back(self):
        src = self.dir / "download.pdf"
        src.write_bytes(b"%PDF")
        dst = self.dir / "Bibdesk" / "Miao  2026.pdf"
        ch = self.lib.change()
        ch.copy_file(str(src), str(dst), move=True)
        ch.set_raw(self.lib.entry("Miao:26"), {"bdsk-file-1": links.encode_file("Bibdesk/Miao  2026.pdf")})
        ch.commit()
        self.assertTrue(dst.exists() and not src.exists())
        self.lib.undo()
        self.assertTrue(src.exists() and not dst.exists())
        self.assertEqual(self.text(), LIB)

    def test_verify_catches_damage(self):
        snap = self.lib.snap
        edits = [bibfile.Edit(1, "@article{Miao:26,\n\ttitle = {x}}")]
        new = bibfile.apply(snap.text, snap.items, edits).replace("Odd Spacing", "Odd")
        with self.assertRaises(bibfile.BibFileError):
            bibfile.verify(snap.text, snap.items, new, edits)


class TestTeX(unittest.TestCase):
    def test_untex(self):
        self.assertEqual(tex.untex(r'Sch{\"o}n Pay{\'a} Kol{\'a}{\v r} {\o}ster \"{u} \c{c} {\ss}'),
                         "Schön Payá Kolář øster ü ç ß")
        self.assertEqual(tex.untex(r"Dom{\'\i}nguez"), "Domínguez")
        self.assertEqual(tex.untex(r"\cite{x} \v{C} $\alpha$"), r"\cite{x} Č $\alpha$")

    def test_tex(self):
        self.assertEqual(tex.tex("Schön Kolář Domínguez Ørsted α"),
                         r'Sch{\"o}n Kol{\'a}{\v r} Dom{\'\i}nguez {\O}rsted α')
        for s in ("Schön Kolář Ørsted ç ß", "Žutić Šmejkal"):
            self.assertEqual(tex.untex(tex.tex(s)), s)

    def test_plain_ascii(self):
        self.assertEqual(tex.plain_ascii(r"{\v Z}uti{\'c} {GaAs} \emph{x}"), "Zutic GaAs x")


class TestNames(unittest.TestCase):
    def test_forms(self):
        n = parse_name("van Heck, Bernard")
        self.assertEqual((n.first, n.von, n.last), ("Bernard", "van", "Heck"))
        n = parse_name("Ludwig van Beethoven")
        self.assertEqual((n.first, n.von, n.last), ("Ludwig", "van", "Beethoven"))
        self.assertEqual(parse_name("Sankar Das Sarma").last, "Sarma")
        self.assertEqual(parse_name("Trambly de Laissardiere, G.").last, "Trambly de Laissardiere")
        self.assertEqual(parse_name("{Barcelona Group}").last, "{Barcelona Group}")
        n = parse_name("Smith, Jr, John")
        self.assertEqual((n.first, n.last, n.jr), ("John", "Smith", "Jr"))


class TestFormats(unittest.TestCase):
    def src(self, **kw):
        return formats.Source({k: v for k, v in kw.items()})

    def gen(self, fmt, kind=formats.CITE_KEY, taken=(), current="", opts=None, **kw):
        return formats.generate(fmt, self.src(**kw), kind, set(taken), current, opts)

    def test_bibdesk_keys(self):
        f = "%a1:%c{Journal}0%y%u0"
        self.assertEqual(self.gen(f, author="Yankowitz, Matthew", journal="Nat. Mater.", year="2014"),
                         "Yankowitz:NM14")
        self.assertEqual(self.gen(f, author="Yankowitz, M.", journal="Nat. Mater.", year="2014",
                                  taken={"Yankowitz:NM14", "yankowitz:nm14a"}), "Yankowitz:NM14b")
        self.assertEqual(self.gen(f, author=r"Pay{\'a}, C.", year="2026"), "Paya:26")
        self.assertEqual(self.gen(f, author="Physica E 40 (1)", journal="Physica E 40 (1), pp. 76-83 (2007)",
                                  year="2007"), "1:PE41P7207")
        self.assertEqual(self.gen("%a1:%c{Journal}%y", author="A, B", journal="Physical Review B", year="2020"),
                         "A:PR20")
        self.assertEqual(self.gen(f, author="de la Fuente, Ana Mar{\\'\\i}a", year="99"), "Fuente:99")
        self.assertEqual(self.gen(f, author="Two Words, A.", year="2001"), "Two-Words:01")

    def test_keeps_current(self):
        f = "%a1:%c{Journal}0%y%u0"
        kw = dict(author="Miao, W.", year="2026")
        self.assertEqual(self.gen(f, taken={"Miao:26", "Miao:26a"}, current="Miao:26a", **kw), "Miao:26a")
        self.assertEqual(self.gen(f, taken={"Other:1"}, current="Other:1", **kw), "Miao:26")

    def test_file_names(self):
        f = "%a1 %c{Journal}0 %Y%u0"
        o4 = formats.Options(file_clean=4)
        self.assertEqual(self.gen(f, formats.LOCAL_FILE, author=r"Pay{\'a}, C.", journal="Phys. Rev. B",
                                  year="2024", opts=o4), "Paya PRB 2024")
        self.assertEqual(self.gen(f, formats.LOCAL_FILE, author=r"B{\"u}ttiker, M.", year="2010",
                                  taken={"Büttiker  2010"}), "Büttiker  2010a")

    def test_more_specifiers(self):
        kw = dict(author="Smith, John and Doe, Jane and Roe, R.", title="The Quick brown fox", year="1999",
                  month="mar", keywords="one, two/three")
        self.assertEqual(self.gen("%a[-][+]2", **kw), "Smith-Doe+")
        self.assertEqual(self.gen("%A[;][.]1", **kw), "Smith.J")
        self.assertEqual(self.gen("%T[3]2", **kw), "Quick-brown")
        self.assertEqual(self.gen("%t5%m%Y", **kw), "The-Q031999")
        self.assertEqual(self.gen("%k[-][+]", **kw), "one+two-three")
        self.assertEqual(self.gen("%f{Year}%n2", **kw), "199900")  # BibDesk starts at 00
        self.assertEqual(self.gen("%[x%]", **kw), "[x]")
        for bad in ("%q", "%%x", "a b"):  # unknown specifier; % and space aren't valid in cite keys
            with self.assertRaises(formats.FormatError):
                self.gen(bad, **kw)

    def test_acronym(self):
        self.assertEqual(formats.acronym("Physical Review X", 0), "PRX")
        self.assertEqual(formats.acronym("Proceedings of the National Academy of Sciences"), "PNAS")
        self.assertEqual(formats.acronym("Phys. Rev. B"), "PR")


class TestSmart(unittest.TestCase):
    def item(self, **f):
        return groups.Item("K:1", "article", f)

    def test_conditions(self):
        c = groups.Condition("Keywords", groups.CONTAIN, "rhombo")
        self.assertTrue(c.matches(self.item(keywords="graphene, Rhombohedral")))
        c = groups.Condition("Keywords", groups.CONTAIN_GROUP, "graphene")
        self.assertTrue(c.matches(self.item(keywords="graphene, rhombohedral")))
        self.assertFalse(c.matches(self.item(keywords="graphenes")))
        c = groups.Condition("Author", groups.CONTAIN_GROUP, "Pablo San-Jose")
        self.assertTrue(c.matches(self.item(author="San-Jose, Pablo and Other, A.")))
        c = groups.Condition("Rating", groups.LARGER, "3")
        self.assertTrue(c.matches(self.item(rating="5")))
        self.assertFalse(c.matches(self.item(rating="2")))
        c = groups.Condition("Any Field", groups.CONTAIN, "twisted")
        self.assertTrue(c.matches(self.item(title="Twisted bilayer")))

    def test_dates(self):
        import datetime as dt
        now = dt.datetime(2026, 12, 13, 15, 0, tzinfo=dt.timezone.utc)
        c = groups.Condition("Date-Added", groups.IN_LAST, "7 1")
        self.assertTrue(c.matches(self.item(**{"date-added": "2026-12-10 10:00:00 +0000"}), now))
        self.assertFalse(c.matches(self.item(**{"date-added": "2026-11-10 10:00:00 +0000"}), now))
        c = groups.Condition("Date-Added", groups.TODAY, "")
        self.assertTrue(c.matches(self.item(**{"date-added": "2026-12-13 01:00:00 +0000"}), now))


class TestLaunch(unittest.TestCase):
    def test_launch_paths(self):
        from bibdesklinux.settings import launch_paths
        with tempfile.TemporaryDirectory() as d:
            a, b, c = (os.path.join(d, n) for n in ("a.bib", "b.bib", "c.bib"))
            for p in (a, b):
                Path(p).write_text("")
            gone = os.path.join(d, "gone.bib")
            self.assertEqual(launch_paths({"launch": "file", "default_library": b, "session": [a]}), [b])
            self.assertEqual(launch_paths({"launch": "file", "default_library": gone, "session": [a]}), [a])
            self.assertEqual(launch_paths({"launch": "session", "default_library": b, "session": [a, gone, b]}),
                             [a, b])
            self.assertEqual(launch_paths({"launch": "session", "session": [], "recent": [gone, b, a]}), [b])
            self.assertEqual(launch_paths({"launch": "session", "session": [c], "recent": []}), [])


class TestSpeedups(unittest.TestCase):
    def test_braces(self):
        text = '@article{k, title = {A {B {C}} "q" \\{x\\}}, note = "a {"} b", year = 2020}'
        it = bibfile.parse(text)[0]
        self.assertEqual([f.raw for f in it.fields], ['{A {B {C}} "q" \\{x\\}}', '"a {"} b"', "2020"])
        self.assertTrue(bibfile.is_delimited("{a}{b}") is False and bibfile.is_delimited("{a{b}c}"))

    def test_lazy_group_item(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.bib")
            Path(p).write_text("@string{prb = {Phys. Rev. B}}\n\n@article{a,\n\tjournal = prb,\n"
                               "\tkeywords = {rhombohedral, x},\n\ttitle = {T}}\n", "utf-8")
            lib = Library(p)
            it = lib.entries[0].group_item()
            self.assertEqual(dict(it.fields), lib.entries[0].plain_fields())
            self.assertEqual(it.fields.get("journal"), "Phys. Rev. B")
            self.assertEqual(it.files, [])
            self.assertTrue(groups.Condition("Keywords", groups.CONTAIN, "rhombo").matches(it))
            self.assertTrue(groups.Condition("Any Field", groups.CONTAIN, "Phys").matches(it))


class TestSafety(unittest.TestCase):
    def test_no_syncthing(self):
        self.assertIsNone(safety.syncthing_state("/tmp/x.bib") if safety.syncthing_config() is None else None)


if __name__ == "__main__":
    unittest.main()
