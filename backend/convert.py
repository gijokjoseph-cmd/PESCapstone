"""Convert uploaded documents (PDF, DOCX, XLSX, CSV, TXT, MD) into the Markdown layout the indexer expects.

Output is a body of `## Section` blocks; knowledge.py adds the front matter. DOCX and XLSX are parsed with the
standard library (zip + XML); PDF text extraction uses pypdf (pure Python). Legacy binary .doc / .xls files are
rejected with a clear message rather than guessed at.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

MAX_BYTES = 4_400_000          # Vercel rejects request bodies above ~4.5 MB
MAX_UNCOMPRESSED = 40_000_000  # zip-bomb guard
MAX_MEMBER = 25_000_000
MAX_PAGES = 400
MAX_ROWS = 5000

SUPPORTED = ("pdf", "docx", "xlsx", "csv", "txt", "md")


class ConvertError(Exception):
    pass


@dataclass
class Converted:
    title: str
    body: str
    kind: str
    warnings: List[str] = field(default_factory=list)
    stats: Dict[str, int] = field(default_factory=dict)


# ----------------------------------------------------------------------------- helpers
def pretty_title(filename: str) -> str:
    stem = re.sub(r"\.[A-Za-z0-9]+$", "", filename.rsplit("/", 1)[-1].rsplit("\\", 1)[-1])
    stem = re.sub(r"[_\-]+", " ", stem).strip()
    return (stem[:1].upper() + stem[1:]) if stem else "Untitled document"


def _clean(text: str) -> str:
    return re.sub(r"[ \t\u00a0]+", " ", text.replace("\x00", "")).strip()


def _open_zip(data: bytes) -> zipfile.ZipFile:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ConvertError("file is not a valid Office document (corrupt or wrong extension)") from exc
    if sum(i.file_size for i in zf.infolist()) > MAX_UNCOMPRESSED:
        raise ConvertError("document expands to too much data")
    return zf


def _xml(zf: zipfile.ZipFile, name: str) -> ET.Element:
    info = zf.getinfo(name)
    if info.file_size > MAX_MEMBER:
        raise ConvertError(f"'{name}' is too large")
    raw = zf.read(name)
    if b"<!DOCTYPE" in raw[:2048] or b"<!ENTITY" in raw[:4096]:
        raise ConvertError("document contains unsafe XML declarations")
    try:
        return ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ConvertError(f"could not parse '{name}'") from exc


def _records(rows: List[List[str]]) -> List[str]:
    """Render table rows as 'Header: value; Header: value' lines, which retrieve far better than pipe tables."""
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        return []
    if len(rows) == 1:
        return ["- " + " | ".join(c for c in rows[0] if c.strip())]
    header = [h.strip() or f"Column {i + 1}" for i, h in enumerate(rows[0])]
    lines = []
    for row in rows[1:]:
        cells = [f"{header[i] if i < len(header) else f'Column {i + 1}'}: {c.strip()}"
                 for i, c in enumerate(row) if c.strip()]
        if cells:
            lines.append("- " + "; ".join(cells))
    return lines


_SMALL = {"of", "and", "the", "for", "to", "in", "on", "a", "an", "or", "with", "at", "by", "vs", "&", "from", "is"}
_BULLET = re.compile(r"^\s*(?:[•●▪◦‣·*\-–—]|\(?\d{1,2}[.)]|\(?[a-z][.)])\s+(?=\S)")
_NUMBERED = re.compile(r"^(?:\d+(?:\.\d+){0,3}|[IVX]{1,5}|[A-Z])[.)]?\s+[A-Z]")
_PAGENO = re.compile(r"^(?:page\s*)?\d{1,4}(?:\s*(?:of|/)\s*\d{1,4})?$", re.I)


def _is_heading(line: str) -> bool:
    words = line.split()
    if not 1 <= len(words) <= 12 or len(line) > 90 or len(line) < 3:
        return False
    if line[-1] in ".,;" or "@" in line or "http" in line.lower() or _BULLET.match(line):
        return False
    letters = [c for c in line if c.isalpha()]
    if len(letters) < 3:
        return False
    if _NUMBERED.match(line) and len(words) >= 2:
        return True
    if line.isupper():
        return True
    significant = [w for w in words if w.lower().strip(":") not in _SMALL]
    return (len(words) <= 8 and bool(significant)
            and all(w[:1].isupper() or not w[:1].isalpha() for w in significant)
            and not line.endswith(("?", "!")))


def _join(parts: List[str]) -> str:
    text = ""
    for part in parts:
        if text.endswith("-") and part[:1].islower() and len(text) > 2 and text[-2].isalpha():
            text = text[:-1] + part  # re-join words hyphenated across lines
        else:
            text = (text + " " + part).strip()
    return text


def _auto_sections(paragraphs: List[str], words_per: int = 220, prefix: str = "Part") -> str:
    out, buf, count, n = [], [], 0, 1
    for p in paragraphs:
        buf.append(p)
        count += len(p.split())
        if count >= words_per:
            out.append(f"## {prefix} {n}\n" + "\n\n".join(buf))
            buf, count, n = [], 0, n + 1
    if buf:
        out.append(f"## {prefix} {n}\n" + "\n\n".join(buf))
    return "\n\n".join(out)


def _structure_pages(pages: List[List[str]]) -> Tuple[str, int, Optional[str]]:
    """Turn per-page text lines into '## heading' sections (PDF / TXT). Falls back to one section per page."""
    total = len(pages)
    if total >= 4:  # drop running headers / footers repeated on most pages
        freq: Dict[str, int] = {}
        for lines in pages:
            for ln in set(l for l in lines if l):
                freq[ln] = freq.get(ln, 0) + 1
        repeated = {ln for ln, c in freq.items() if c >= max(3, int(total * 0.6))}
    else:
        repeated = set()

    sections: List[Tuple[str, List[str]]] = []
    head, paras, buf = "", [], []
    heads_found = 0
    doc_title: Optional[str] = None

    def flush_buf():
        if buf:
            paras.append(_join(buf))
            buf.clear()

    def close_section():
        nonlocal paras
        flush_buf()
        if paras:
            sections.append((head, paras))
        paras = []

    for page_no, lines in enumerate(pages, start=1):
        for raw in lines:
            line = _clean(raw)
            if line in repeated or _PAGENO.match(line):
                continue
            if not line:
                flush_buf()
            elif _BULLET.match(line):
                flush_buf()
                paras.append("- " + _BULLET.sub("", line, count=1))
            elif _is_heading(line):
                if head and not paras and not buf and not sections and doc_title is None:
                    doc_title = re.sub(r" \(p\. \d+\)$", "", head)  # a lone first heading is the document title
                close_section()
                heading_text = re.sub(r"^(?:\d+(?:\.\d+){0,3}|[IVX]{1,5})[.)]\s+", "", line).strip() or line
                head = f"{heading_text} (p. {page_no})" if total > 1 else heading_text
                heads_found += 1
            else:
                buf.append(line)
    close_section()

    usable = [s for s in sections if s[0]]
    if heads_found >= 2 and len(usable) >= 2:
        out = []
        for h, ps in sections:
            out.append(f"## {h or 'Overview'}\n" + "\n\n".join(ps))
        return "\n\n".join(out), heads_found, doc_title

    # no reliable headings: one section per page (or fixed-size parts for single-page text)
    if total > 1:
        out = []
        for i, lines in enumerate(pages, start=1):
            paras2, cur = [], []
            for raw in lines:
                line = _clean(raw)
                if line in repeated or _PAGENO.match(line):
                    continue
                if not line:
                    if cur:
                        paras2.append(_join(cur)); cur = []
                elif _BULLET.match(line):
                    if cur:
                        paras2.append(_join(cur)); cur = []
                    paras2.append("- " + _BULLET.sub("", line, count=1))
                else:
                    cur.append(line)
            if cur:
                paras2.append(_join(cur))
            if paras2:
                out.append(f"## Page {i}\n" + "\n\n".join(paras2))
        return "\n\n".join(out), 0, doc_title
    flat = [p for _, ps in sections for p in ps]
    return _auto_sections(flat), 0, doc_title


# ----------------------------------------------------------------------------- PDF
def _pdf(data: bytes, filename: str) -> Converted:
    if b"%PDF" not in data[:1024]:
        raise ConvertError("file does not look like a PDF")
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ConvertError("PDF support needs the 'pypdf' package (pip install pypdf)") from exc
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ConvertError("the PDF is password protected")
        count = len(reader.pages)
        pages: List[List[str]] = []
        for page in list(reader.pages)[:MAX_PAGES]:
            try:
                pages.append((page.extract_text() or "").splitlines())
            except Exception:  # a single broken page should not fail the document
                pages.append([])
    except ConvertError:
        raise
    except Exception as exc:
        raise ConvertError(f"could not read the PDF ({type(exc).__name__})") from exc
    if sum(len(l) for p in pages for l in p) < 40:
        raise ConvertError("no extractable text found - this looks like a scanned PDF (OCR is not supported)")
    body, heads, found_title = _structure_pages(pages)
    warnings = []
    if count > MAX_PAGES:
        warnings.append(f"only the first {MAX_PAGES} of {count} pages were converted")
    if heads == 0:
        warnings.append("no clear headings detected; sections were split per page")
    return Converted(found_title or pretty_title(filename), body, "pdf", warnings,
                     {"pages": min(count, MAX_PAGES), "headings": heads})


# ----------------------------------------------------------------------------- DOCX
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _w_blocks(parent: ET.Element):
    for el in parent:
        if el.tag in (_W + "p", _W + "tbl"):
            yield el
        elif el.tag == _W + "sdt":
            content = el.find(_W + "sdtContent")
            if content is not None:
                yield from _w_blocks(content)


def _w_text(p: ET.Element) -> str:
    out = []
    for el in p.iter():
        if el.tag == _W + "t" and el.text:
            out.append(el.text)
        elif el.tag in (_W + "tab", _W + "br", _W + "cr"):
            out.append(" ")
    return _clean("".join(out))


def _docx(data: bytes, filename: str) -> Converted:
    zf = _open_zip(data)
    if "word/document.xml" not in zf.namelist():
        raise ConvertError("not a valid .docx file")
    doc = _xml(zf, "word/document.xml")
    styles: Dict[str, str] = {}
    if "word/styles.xml" in zf.namelist():
        for st in _xml(zf, "word/styles.xml").iter(_W + "style"):
            name = st.find(_W + "name")
            styles[st.get(_W + "styleId", "")] = (name.get(_W + "val", "") if name is not None else "").lower()
    body = doc.find(_W + "body")
    if body is None:
        raise ConvertError("the document has no body")

    blocks: List[Tuple[str, object, str]] = []  # (kind, payload, extra)
    doc_title: Optional[str] = None
    for el in _w_blocks(body):
        if el.tag == _W + "tbl":
            rows = []
            for tr in el.iter(_W + "tr"):
                rows.append([" ".join(filter(None, (_w_text(p) for p in tc.iter(_W + "p"))))
                             for tc in tr.findall(_W + "tc")])
            if rows:
                blocks.append(("table", rows, ""))
            continue
        text = _w_text(el)
        if not text:
            continue
        ppr = el.find(_W + "pPr")
        sid = ""
        if ppr is not None and ppr.find(_W + "pStyle") is not None:
            sid = ppr.find(_W + "pStyle").get(_W + "val", "")
        sname = styles.get(sid, sid).lower()
        m = re.match(r"heading\s*(\d)", sname) or re.match(r"heading(\d)", sid.lower())
        if sname == "title" and doc_title is None:
            doc_title = text
        elif m:
            blocks.append(("h", text, m.group(1)))
        elif (ppr is not None and ppr.find(_W + "numPr") is not None) or "list" in sname:
            blocks.append(("li", text, ""))
        else:
            blocks.append(("p", text, ""))

    levels = sorted({int(b[2]) for b in blocks if b[0] == "h"})
    warnings: List[str] = []
    if levels:
        top = levels[0]
        tops = [b for b in blocks if b[0] == "h" and int(b[2]) == top]
        first_h = next(b for b in blocks if b[0] == "h")
        if len(tops) == 1 and first_h is tops[0] and len(levels) > 1:
            doc_title = doc_title or tops[0][1]
            blocks.remove(tops[0])
            top = levels[1]
    lines: List[str] = []
    has_h = any(b[0] == "h" for b in blocks)
    paragraphs_only: List[str] = []
    prev = ""
    for kind, payload, extra in blocks:
        if kind == "h":
            lines += ["", ("## " if int(extra) <= top else "### ") + str(payload), ""]
        elif kind == "li":
            lines.append("- " + str(payload))
            paragraphs_only.append("- " + str(payload))
        elif kind == "table":
            lines += [""] + _records(payload) + [""]  # type: ignore[arg-type]
            paragraphs_only.append("\n".join(_records(payload)))  # type: ignore[arg-type]
        else:
            lines += ["", str(payload), ""]
            paragraphs_only.append(str(payload))
        prev = kind
    if not paragraphs_only and not has_h:
        raise ConvertError("no text found in the document")
    if has_h:
        md = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
        if not md.startswith("## "):
            md = "## Overview\n" + md
    else:
        warnings.append("no heading styles found; sections were split into fixed-size parts")
        md = _auto_sections(paragraphs_only)
    return Converted(doc_title or pretty_title(filename), md, "docx", warnings,
                     {"headings": sum(1 for b in blocks if b[0] == "h"),
                      "tables": sum(1 for b in blocks if b[0] == "table")})


# ----------------------------------------------------------------------------- XLSX
_M = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_BUILTIN_DATE_FMTS = set(range(14, 23)) | {27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 45, 46, 47, 50, 51, 52, 53, 54, 55, 56, 57, 58}


def _col_index(ref: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group():  # type: ignore[union-attr]
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _fmt_number(raw: str) -> str:
    try:
        x = float(raw)
    except ValueError:
        return raw
    return str(int(x)) if x == int(x) and abs(x) < 1e15 else f"{x:.10g}"


def _xlsx(data: bytes, filename: str) -> Converted:
    zf = _open_zip(data)
    names = set(zf.namelist())
    if "xl/workbook.xml" not in names:
        raise ConvertError("not a valid .xlsx file")
    wb = _xml(zf, "xl/workbook.xml")
    pr = wb.find(_M + "workbookPr")
    epoch = dt.datetime(1904, 1, 1) if pr is not None and pr.get("date1904") in ("1", "true") else dt.datetime(1899, 12, 30)

    rels: Dict[str, str] = {}
    if "xl/_rels/workbook.xml.rels" in names:
        for rel in _xml(zf, "xl/_rels/workbook.xml.rels"):
            target = rel.get("Target", "")
            rels[rel.get("Id", "")] = target.lstrip("/") if target.startswith("/") else "xl/" + target

    shared: List[str] = []
    if "xl/sharedStrings.xml" in names:
        for si in _xml(zf, "xl/sharedStrings.xml").iter(_M + "si"):
            parts = [t.text or "" for t in si.findall(_M + "t")] + \
                    [t.text or "" for t in si.findall(f"{_M}r/{_M}t")]
            shared.append("".join(parts))

    date_xf: set = set()
    if "xl/styles.xml" in names:
        st = _xml(zf, "xl/styles.xml")
        custom = {}
        for nf in st.iter(_M + "numFmt"):
            code = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", nf.get("formatCode", "")).lower()
            custom[int(nf.get("numFmtId", "0"))] = bool(re.search(r"[ymdhs]", code))
        xfs = st.find(_M + "cellXfs")
        if xfs is not None:
            for i, xf in enumerate(xfs):
                fid = int(xf.get("numFmtId", "0"))
                if fid in _BUILTIN_DATE_FMTS or custom.get(fid):
                    date_xf.add(i)

    out: List[str] = []
    warnings: List[str] = []
    total_rows = 0
    sheets = [(s.get("name", "Sheet"), s.get(_R + "id", "")) for s in wb.iter(_M + "sheet")]
    for name, rid in sheets:
        path = rels.get(rid)
        if not path or path not in names:
            continue
        sheet = _xml(zf, path)
        rows: List[List[str]] = []
        truncated = False
        for row in sheet.iter(_M + "row"):
            if len(rows) >= MAX_ROWS:
                truncated = True
                break
            cells: Dict[int, str] = {}
            for c in row.findall(_M + "c"):
                ref, ctype = c.get("r", ""), c.get("t", "")
                if not ref:
                    continue
                v = c.find(_M + "v")
                val = ""
                if ctype == "inlineStr":
                    val = "".join(t.text or "" for t in c.iter(_M + "t"))
                elif v is not None and v.text is not None:
                    if ctype == "s":
                        idx = int(v.text)
                        val = shared[idx] if 0 <= idx < len(shared) else ""
                    elif ctype == "b":
                        val = "TRUE" if v.text == "1" else "FALSE"
                    elif ctype in ("str", "d"):
                        val = v.text
                    elif ctype == "e":
                        val = ""
                    elif int(c.get("s", "0") or 0) in date_xf:
                        try:
                            stamp = epoch + dt.timedelta(days=float(v.text))
                            val = stamp.strftime("%Y-%m-%d") if stamp.time() == dt.time(0) else stamp.strftime("%Y-%m-%d %H:%M")
                        except (ValueError, OverflowError):
                            val = v.text
                    else:
                        val = _fmt_number(v.text)
                cells[_col_index(ref)] = _clean(val)
            if cells:
                width = max(cells) + 1
                rows.append([cells.get(i, "") for i in range(width)])
        lines = _records(rows)
        if lines:
            total_rows += len(lines)
            out.append(f"## {name}\n" + "\n".join(lines))
        if truncated:
            warnings.append(f"sheet '{name}' truncated to {MAX_ROWS} rows")
    if not out:
        raise ConvertError("no data found in the workbook")
    return Converted(pretty_title(filename), "\n\n".join(out), "xlsx", warnings,
                     {"sheets": len(out), "rows": total_rows})


# ----------------------------------------------------------------------------- CSV / TXT / MD
def _csv(data: bytes, filename: str) -> Converted:
    text = data.decode("utf-8-sig", "replace")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = [[_clean(c) for c in r] for r in csv.reader(io.StringIO(text), dialect)][:MAX_ROWS + 1]
    lines = _records(rows)
    if not lines:
        raise ConvertError("no data found in the file")
    warnings = [f"truncated to {MAX_ROWS} rows"] if len(rows) > MAX_ROWS else []
    return Converted(pretty_title(filename), "## Data\n" + "\n".join(lines), "csv", warnings, {"rows": len(lines)})


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
    return data.decode("utf-8", "replace")


def _txt(data: bytes, filename: str) -> Converted:
    text = _decode(data)
    if not text.strip():
        raise ConvertError("the file is empty")
    body, heads, found_title = _structure_pages([text.splitlines()])
    warnings = [] if heads else ["no clear headings detected; sections were split into fixed-size parts"]
    return Converted(found_title or pretty_title(filename), body, "txt", warnings, {"headings": heads})


def _md(data: bytes, filename: str) -> Converted:
    text = _decode(data).strip()
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            text = parts[2].strip()
    title = None
    m = re.match(r"#\s+(.+)\n", text)
    if m:
        title, text = m.group(1).strip(), text[m.end():].strip()
    if not text:
        raise ConvertError("the file is empty")
    if not re.search(r"^## +", text, flags=re.M):
        text = _auto_sections([p for p in re.split(r"\n\s*\n", text) if p.strip()])
    elif not text.startswith("## "):
        text = "## Overview\n" + text
    return Converted(title or pretty_title(filename), text, "md", [], {})


# ----------------------------------------------------------------------------- entry point
def convert(filename: str, data: bytes) -> Converted:
    if not data:
        raise ConvertError("the file is empty")
    if len(data) > MAX_BYTES:
        raise ConvertError(f"file is larger than {MAX_BYTES // 1_000_000:.1f} MB; split it or upload a smaller export")
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext in ("doc", "xls", "ppt", "pptx", "rtf"):
        hint = {"doc": "Word", "xls": "Excel"}.get(ext)
        raise ConvertError(f"legacy .{ext} files are not supported - open it and 'Save As' "
                           + (f".{ext}x ({hint})" if hint else "PDF or .docx") + ", then upload again")
    if ext not in SUPPORTED:
        raise ConvertError(f"unsupported file type '.{ext}'. Supported: " + ", ".join("." + s for s in SUPPORTED))
    if ext in ("docx", "xlsx") and not data.startswith(b"PK"):
        raise ConvertError(f"the file is not a real .{ext} (it may be a legacy .{ext[:-1]} renamed)")
    return {"pdf": _pdf, "docx": _docx, "xlsx": _xlsx, "csv": _csv, "txt": _txt, "md": _md}[ext](data, filename)
