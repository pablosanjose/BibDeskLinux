"""Import from an arXiv abstract page, as BibDesk does.

Ported from BibDesk's BDSKArxivParser.m (abstract pages only): BibDesk reads the
page's HTML, not arXiv's API. An entry gets eprint (the id, without version),
title and abstract (TeX kept, as the page has it), author (the names joined by
"and"), doi and the journal reference (journal, volume, pages, year) when the
page has them, year and month from the id otherwise; its linked URLs are the PDF
(with ".pdf"), the abstract page and the DOI. The url field is the PDF, as in a
library made by BibDesk. No PDF is downloaded."""
from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Dict, List, Optional, Tuple

from . import __version__

TIMEOUT = 30  # seconds, for the whole page

# https://arxiv.org/abs/2612.15749, …v2, old ids (cond-mat/0101001), mirrors (fr.arxiv.org), export.
_ABS = re.compile(r"\s*https?://(?:[a-z]+\.)?arxiv\.org/abs/((?:\d{4}\.\d{4,5})|(?:[a-z][a-z.-]*/\d{7}))"
                  r"(v\d+)?/?\s*$", re.I)

_EPRINT1 = re.compile(r"([0-9]{2})([0-9]{2})\.([0-9]{4,5})", re.M)
_EPRINT2 = re.compile(r"([0-9]{2})([0-9]{2})([0-9]{3})", re.M)
_JOURNAL1 = re.compile(r"(.+) +([^ ]+) +\(([0-9]{4})\) +([^ ]+)", re.M)
_JOURNAL2 = re.compile(r"(.+[^0-9]) +([^ ]+), +([^ ]+) +\(([0-9]{4})\)", re.M)
_JOURNAL3 = re.compile(r"(.+[^0-9])([0-9]+):(.*),([0-9]{4})", re.M)


class ArxivError(Exception):
    """The page could not be fetched (network, server)."""


def abs_url(source: str) -> Optional[str]:
    """The abstract page's URL if source is one (with or without a version), else None."""
    m = _ABS.match(source or "")
    if not m:
        return None
    u = urllib.parse.urlsplit(source.strip())
    return f"https://{u.netloc.lower()}/abs/{m.group(1)}{m.group(2) or ''}"


def fetch(url: str, timeout: float = TIMEOUT) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": f"BibDeskLinux/{__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read(8 << 20)
            charset = r.headers.get_content_charset() or "utf-8"
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return ""  # no such paper: nothing to parse
        raise ArxivError(f"arXiv answered {e.code} {e.reason}")
    except (urllib.error.URLError, OSError, ValueError) as e:
        reason = getattr(e, "reason", None) or e
        raise ArxivError(f"arXiv could not be reached: {reason}")
    return data.decode(charset, errors="replace")


# ---------------------------------------------------------------- a small DOM

class Node:
    def __init__(self, tag: str, attrs: Dict[str, str], parent: Optional["Node"]):
        self.tag, self.attrs, self.parent = tag, attrs, parent
        self.children: List[object] = []  # Node or str

    def classes(self) -> List[str]:
        return (self.attrs.get("class") or "").split()

    def text(self, skip_descriptor: bool = True) -> str:
        """The text inside, as BibDesk's textString (BibDesk's results have no "Title:"
        or "Abstract:" label: the descriptor spans are left out)."""
        out = []
        for c in self.children:
            if isinstance(c, str):
                out.append(c)
            elif not (skip_descriptor and "descriptor" in c.classes()) and c.tag not in ("script", "style"):
                out.append(c.text(skip_descriptor))
        return "".join(out)

    def find_all(self, pred) -> List["Node"]:
        out = []
        for c in self.children:
            if isinstance(c, Node):
                if pred(c):
                    out.append(c)
                out.extend(c.find_all(pred))
        return out

    def find(self, pred) -> Optional["Node"]:
        got = self.find_all(pred)
        return got[0] if got else None


_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class _Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", {}, None)
        self.cur = self.root

    def handle_starttag(self, tag, attrs):
        n = Node(tag, {k: v or "" for k, v in attrs}, self.cur)
        self.cur.children.append(n)
        if tag not in _VOID:
            self.cur = n

    def handle_startendtag(self, tag, attrs):
        self.cur.children.append(Node(tag, {k: v or "" for k, v in attrs}, self.cur))

    def handle_endtag(self, tag):
        n = self.cur
        while n is not None and n.tag != tag:
            n = n.parent
        if n is not None and n.parent is not None:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.children.append(data)


def _dom(html: str) -> Node:
    b = _Builder()
    b.feed(html)
    b.close()
    return b.root


def _is(tag: str, cls: str = "", id: str = ""):
    def pred(n: Node) -> bool:
        return n.tag == tag and (not cls or cls in n.classes()) and (not id or n.attrs.get("id") == id)
    return pred


def _clean(s: str) -> str:
    return " ".join(s.split())


# ---------------------------------------------------------------- the parser

def parse(html: str, url: str) -> List[Tuple[str, List[Tuple[str, str]]]]:
    """The entries of an abstract page: (type, [(field, value)…], [linked URLs…]), values
    as plain text (Unicode, TeX kept as on the page). Empty if the page is not one."""
    root = _dom(html)
    host = urllib.parse.urlsplit(url).netloc or "arxiv.org"
    out = []
    for res in root.find_all(_is("div", id="abs")):
        fields: Dict[str, str] = {}
        urls: List[str] = []
        meta = res.find(_is("div", cls="metatable"))
        idcell = meta.find(_is("td", cls="arxivid")) if meta else None
        link = None
        if idcell:
            link = next((a for a in idcell.find_all(_is("a")) if "arXiv:" in a.text()), None)
        if link is not None:
            s = _clean(link.text())
            if s.lower().startswith("arxiv:"):
                s = s[6:]
            fields["eprint"] = s
            href = link.attrs.get("href")
            if href:
                urls.append(href if "://" in href else urllib.parse.urljoin(url, href))
        # the PDF: the page's "View PDF" link (BibDesk: an a containing "PDF" in the full-text box)
        pdf = None
        page = res
        while page.parent is not None and page.tag != "#root":
            page = page.parent
        box = page.find(_is("div", cls="full-text"))
        if box:
            pdf = next((a for a in box.find_all(_is("a")) if "PDF" in a.text() and a.attrs.get("href")), None)
        if pdf is not None:
            s = pdf.attrs["href"]
            if "://" not in s:
                s = urllib.parse.urljoin(url, s)
            if not s.lower().endswith(".pdf"):
                s += ".pdf"
            urls.insert(0, s)
        elif fields.get("eprint"):
            urls.insert(0, f"https://{host}/pdf/{fields['eprint']}.pdf")
        doi = meta.find(_is("td", cls="doi")) if meta else None
        a = doi.find(_is("a")) if doi else None
        if a is not None:
            s = _clean(a.text())
            if s:
                fields["doi"] = s
                urls.append(s if "://" in s else "https://doi.org/" + urllib.parse.quote(s, safe="/"))
        title = res.find(lambda n: n.tag == "h1" and "title" in n.classes())
        if title is not None and _clean(title.text()):
            fields["title"] = _clean(title.text())
        authors = res.find(_is("div", cls="authors"))
        names = [_clean(a.text()) for a in authors.find_all(_is("a"))] if authors else []
        if names:
            fields["author"] = " and ".join(n for n in names if n)
        jref = meta.find(_is("td", cls="jref")) if meta else None
        if jref is not None and _clean(jref.text()):
            s = _clean(jref.text())
            m = _JOURNAL1.search(s)
            if m:
                fields.update(journal=m.group(1), volume=m.group(2), year=m.group(3), pages=m.group(4))
            else:
                m = _JOURNAL2.search(s) or _JOURNAL3.search(s)
                if m:
                    fields.update(journal=m.group(1), volume=m.group(2), pages=m.group(3), year=m.group(4))
                else:
                    fields["journal"] = s
        abstract = res.find(lambda n: n.tag == "blockquote" and "abstract" in n.classes())
        if abstract is not None and _clean(abstract.text()):
            fields["abstract"] = _clean(abstract.text())
        if "year" not in fields and fields.get("eprint"):
            m = _EPRINT1.search(fields["eprint"])
            if m:
                fields["year"], fields["month"] = "20" + m.group(1), m.group(2)
            else:
                m = _EPRINT2.search(fields["eprint"])
                if m:
                    fields["year"] = ("20" if int(m.group(1)) < 90 else "19") + m.group(1)
                    fields["month"] = m.group(2)
        if not fields:
            continue
        if urls:
            fields["url"] = urls[0]
        out.append(("article", sorted(fields.items()), urls))
    return out
