"""Read the text and table rows of a source document WITHOUT markitdown.

This is the independent reference the conversion is compared with.
"""

import csv
import datetime
import io
import posixpath
import re
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).parent))
from _common import badness, decode_bytes, natural_share, split_eol  # noqa: E402
from check_fidelity import read_reference  # noqa: E402
from pdf_layout import drop_furniture, read_layout  # noqa: E402

SPREADSHEETS = {".xlsx", ".xls", ".csv"}
SUPPORTED = {".pdf", ".docx", ".pptx", ".html", ".htm", ".epub", ".md"} | SPREADSHEETS

MAX_UNPACKED = 500 * 1024 * 1024  # bytes of an Office or EPUB file once unpacked
MAX_CELLS = 5_000_000  # cells of one sheet, empty ones included


@dataclass
class Source:
    text: str = ""
    rows: list = field(default_factory=list)  # one list of cell strings per table row
    sheets: list = field(default_factory=list)  # (name, rows), spreadsheets only
    size: str = ""  # "12 pages", "8 slides"...
    notes: list = field(default_factory=list)  # facts the user or a reviewer must know
    table_pages: list = field(default_factory=list)  # PDF pages holding a ruled table
    page_texts: list = field(default_factory=list)  # PDF only, text of each page
    layout: object = None  # PDF only, see pdf_layout.Layout


def local(element):
    return element.tag.rsplit("}", 1)[-1] if isinstance(element.tag, str) else ""


def xml_text(element):
    """Visible text of a WordprocessingML or DrawingML tree, one line per paragraph."""
    out = []

    def walk(node):
        name = local(node)
        if name in ("Fallback", "delText", "instrText"):
            return
        if name == "t" and not node.tag.endswith("/math}t"):
            out.append(node.text or "")
        elif name in ("tab", "br", "cr"):
            out.append(" ")
        for child in node:
            walk(child)
        if name == "p":
            out.append("\n")

    walk(element)
    return "".join(out)


def xml_rows(element):
    return [
        [" ".join(xml_text(cell).split()) for cell in row if local(cell) == "tc"]
        for row in element.iter()
        if local(row) == "tr"
    ]


def read_docx(path):
    from defusedxml import ElementTree

    src, text = Source(), []
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        for name in names:
            if re.fullmatch(r"word/(document|footnotes|endnotes|diagrams/data\d*)\.xml", name):
                root = ElementTree.fromstring(archive.read(name))
                text.append(xml_text(root))
                src.rows += xml_rows(root)
                equations = sum(1 for e in root.iter() if local(e) == "oMath")
                if equations:
                    src.notes.append(f"{equations} equations: not compared by the scripts")
            elif re.fullmatch(r"word/(header|footer)\d*\.xml", name):
                if xml_text(ElementTree.fromstring(archive.read(name))).strip():
                    src.notes.append("page headers or footers are not converted")
    src.notes = list(dict.fromkeys(src.notes))
    src.text = "\n".join(text)
    return src


def read_pptx(path):
    from defusedxml import ElementTree
    from pptx import Presentation

    src, text = Source(), []
    deck = Presentation(str(path))

    def charts(shapes):
        for shape in shapes:
            if getattr(shape, "shapes", None) is not None:
                yield from charts(shape.shapes)
            elif getattr(shape, "has_chart", False):
                yield shape.chart

    for slide in deck.slides:
        text.append(xml_text(slide._element))
        src.rows += xml_rows(slide._element)
        for rel in slide.part.rels.values():
            if rel.reltype.endswith("/diagramData"):
                text.append(xml_text(ElementTree.fromstring(rel.target_part.blob)))
        for chart in charts(slide.shapes):
            try:
                if chart.has_title:
                    text.append(chart.chart_title.text_frame.text)
                plot = chart.plots[0]
                text.append(" ".join(str(c) for c in plot.categories))
                for series in plot.series:
                    text.append(f"{series.name} " + " ".join(str(v) for v in series.values))
            except (IndexError, KeyError, ValueError, AttributeError):
                src.notes.append("a chart could not be read")
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            text.append(slide.notes_slide.notes_text_frame.text)
    src.text, src.size = "\n".join(text), f"{len(deck.slides)} slides"
    return src


def cell_text(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    if isinstance(value, datetime.datetime) and value.time() == datetime.time():
        return value.date().isoformat()
    return " ".join(str(value).split())


def check_cells(name, rows, columns):
    if rows * columns > MAX_CELLS:
        raise ValueError(f"sheet {name!r} is {rows} x {columns} cells, the limit is {MAX_CELLS}: delete its unused rows and columns")


def check_unpacked(path):
    """Python reads no more than the size that an entry declares, so the declared sizes are enough."""
    with zipfile.ZipFile(path) as archive:
        size = sum(entry.file_size for entry in archive.infolist())
    if size > MAX_UNPACKED:
        raise ValueError(f"{size // 1024 ** 2} MB once unpacked, the limit is {MAX_UNPACKED // 1024 ** 2} MB")


def add_sheet(src, name, rows):
    """Keep the used rectangle only: no empty row, no empty column."""
    rows = [row for row in rows if any(row)]
    width = max((len(row) for row in rows), default=0)
    check_cells(name, len(rows), width)
    rows = [row + [""] * (width - len(row)) for row in rows]
    keep = [i for i in range(width) if any(row[i] for row in rows)]
    rows = [[row[i] for i in keep] for row in rows]
    src.sheets.append((name, rows))
    src.rows += rows


def read_xlsx(path):
    import openpyxl

    src = Source()
    values = openpyxl.load_workbook(path, data_only=True)
    formulas = openpyxl.load_workbook(path)
    lost = 0
    for sheet in values.worksheets:
        check_cells(sheet.title, sheet.max_row, sheet.max_column)
        add_sheet(src, sheet.title, [[cell_text(c) for c in row] for row in sheet.iter_rows(values_only=True)])
        for with_value, with_formula in zip(sheet.iter_rows(), formulas[sheet.title].iter_rows()):
            lost += sum(1 for v, f in zip(with_value, with_formula) if f.data_type == "f" and v.value is None)
    if lost:
        src.notes.append(f"{lost} formulas have no stored result: open and save the workbook in Excel first")
    return src


def read_xls(path):
    import xlrd

    src = Source()
    book = xlrd.open_workbook(str(path))

    def value(cell):
        if cell.ctype == xlrd.XL_CELL_DATE:
            try:
                return cell_text(xlrd.xldate_as_datetime(cell.value, book.datemode))
            except (ValueError, OverflowError):
                return cell_text(cell.value)
        if cell.ctype == xlrd.XL_CELL_BOOLEAN:
            return str(bool(cell.value))
        if cell.ctype == xlrd.XL_CELL_ERROR:
            return xlrd.error_text_from_code.get(cell.value, "#ERR")
        return cell_text(cell.value)

    for sheet in book.sheets():
        check_cells(sheet.name, sheet.nrows, sheet.ncols)
        add_sheet(src, sheet.name, [[value(c) for c in sheet.row(i)] for i in range(sheet.nrows)])
    return src


def read_csv(path):
    data = Path(path).read_bytes()
    text, encoding = decode_bytes(data)
    guessed = False
    if "fallback" in encoding:  # neither UTF-8 nor UTF-16
        natural, total = natural_share(text)
        encoding = "cp1252"
        if badness(text) or natural < 0.9 * total:
            from charset_normalizer import from_bytes

            best = from_bytes(data).best()
            guessed = True
            if best:
                text, encoding = str(best), best.encoding
    text = split_eol(text.lstrip("\ufeff"))[0]
    first = next((line for line in text.split("\n") if line.strip()), "")
    delimiter = max(";\t,|", key=first.count) if re.search(r"[;\t,|]", first) else ","
    src = Source(notes=[f"read as {encoding}, separator {delimiter!r}"] + (["ENCODING_GUESSED"] if guessed else []))
    add_sheet(src, "", [[" ".join(c.split()) for c in row] for row in csv.reader(io.StringIO(text), delimiter=delimiter)])
    return src


def read_markup(data):
    """(text, rows) of an HTML or XHTML document."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(data, "html.parser")
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    body = soup.body or soup
    rows = [
        [" ".join(c.get_text(" ").split()) for c in tr.find_all(["td", "th"], recursive=False)]
        for tr in body.find_all("tr")
    ]
    for tag in body.find_all(["p", "div", "li", "tr", "td", "th", "br", "h1", "h2", "h3", "h4", "h5", "h6"]):
        tag.append("\n")
    return body.get_text(), rows


def read_epub(path):
    from defusedxml import ElementTree

    src, text = Source(), []
    with zipfile.ZipFile(path) as archive:
        container = ElementTree.fromstring(archive.read("META-INF/container.xml"))
        opf_path = next(e.get("full-path") for e in container.iter() if local(e) == "rootfile")
        opf = ElementTree.fromstring(archive.read(opf_path))
        files = {e.get("id"): e.get("href") for e in opf.iter() if local(e) == "item"}
        spine = [e.get("idref") for e in opf.iter() if local(e) == "itemref"]
        for ref in spine:
            name = posixpath.normpath(posixpath.join(posixpath.dirname(opf_path), unquote(files[ref])))
            chapter, rows = read_markup(archive.read(name))
            text.append(chapter)
            src.rows += rows
    src.text, src.size = "\n".join(text), f"{len(spine)} chapters"
    return src


def is_filled(rows):
    """A real table, not a frame or a page decoration."""
    cells = [c for row in rows for c in row]
    return len(rows) > 1 and len(rows[0]) > 1 and sum(1 for c in cells if c and c.strip()) >= 0.5 * len(cells)


def read_pdf(path):
    import pdfplumber

    src = Source(text=read_reference(path))
    pictures = []
    with pdfplumber.open(path) as pdf:
        src.size = f"{len(pdf.pages)} pages"
        src.layout = read_layout(pdf)
        for number, page in enumerate(pdf.pages, 1):
            tables = page.find_tables()
            if any(is_filled(t.extract()) for t in tables):
                src.table_pages.append(number)
            if any(i["width"] > 40 and i["height"] > 40 for i in page.images):
                pictures.append(number)
            src.page_texts.append(page.extract_text(x_tolerance_ratio=0.15) or "")
        if len(src.text.split()) < 5 * len(pdf.pages):
            src.notes.append("NO_TEXT_LAYER")
    if pictures:
        src.notes.append(f"pictures not converted, on pages {pictures}")
    furniture = src.layout.furniture
    if furniture:
        src.text = drop_furniture(src.text, src.layout)
        names = list(dict.fromkeys(ln.text for ln in furniture if re.search(r"[^\W\d]", ln.text)))
        shown = "; ".join(names[:10]) if names else "numbers only"
        src.notes.append(f"{len(furniture)} running headers, footers or page numbers removed: {shown}")
    return src


def read_source(path):
    path = Path(path)
    ext = path.suffix.lower()
    if ext in (".docx", ".pptx", ".xlsx", ".epub"):
        check_unpacked(path)
    if ext == ".docx":
        src = read_docx(path)
    elif ext == ".pptx":
        src = read_pptx(path)
    elif ext == ".xlsx":
        src = read_xlsx(path)
    elif ext == ".xls":
        src = read_xls(path)
    elif ext == ".csv":
        src = read_csv(path)
    elif ext == ".epub":
        src = read_epub(path)
    elif ext == ".pdf":
        src = read_pdf(path)
    else:
        text, rows = read_markup(Path(path).read_bytes())
        src = Source(text=text, rows=rows)
    if src.sheets:
        src.size = src.size or f"{len(src.sheets)} sheets, {len(src.rows)} rows"
        src.text = "\n".join(f"{name}\n" + "\n".join("| " + " | ".join(r) for r in rows) for name, rows in src.sheets)
    src.rows = [row for row in src.rows if any(row)]
    return src
