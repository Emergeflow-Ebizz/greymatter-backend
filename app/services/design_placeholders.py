"""Placeholders in an uploaded template design (a PDF exported from Canva, Figma, ...).

The admin's PDF carries sample text. Each text block on a page becomes a placeholder: its
box, angle, font, size, colour and alignment, plus the sample words. The page is then drawn
again without that text (and without small marks that belong to it, such as a brush stroke
under one word), which gives the clean background a carousel slide is laid on. The doctor's
words go in the placeholders' boxes, drawn by the web app.

A placeholder's role:
  content  the content model writes it for the carousel's topic (a title, a paragraph...)
  brand    filled with the doctor's own details (name, clinic, phone)
  fixed    stays exactly as designed: it is left in the background image

Boxes are fractions of the page (x, y from the top left; w of the page width, h of the page
height) in the text's own frame, turned by `angle` degrees clockwise about the box's top
left corner. Sizes are fractions of the page width, so they scale to any canvas.

Objects in the PDF are addressed by their path: the index on the page, then the index
inside each form object (Canva nests text in groups). The original PDF is kept, so the
backgrounds can be drawn again whenever the admin changes a role.
"""

from __future__ import annotations

import ctypes
import io
import math
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from PIL import Image

PAGE_WIDTH = 1080
_HIDE = 1e6
"""Hidden objects are moved this far off the page (pdfium can't remove from groups)."""

ROLES = ("content", "brand", "fixed")
BRAND_SOURCES = ("doctor_name", "clinic_name", "phone", "clinic_address")
ALIGNS = ("left", "center", "right")

# Canva and other design tools' faces, mapped to the closest face the studio offers
# (app/schemas/studio.py STUDIO_FONTS). Matched on the start of the family name, lower case.
FONT_MAP: tuple[tuple[str, str], ...] = (
    ("poppins", "Poppins"), ("dm sans", "DM Sans"), ("montserrat", "Montserrat"), ("inter", "Inter"),
    ("open sans", "Open Sans"), ("lato", "Lato"), ("quicksand", "Quicksand"), ("raleway", "Raleway"),
    ("nunito", "Nunito"), ("work sans", "Work Sans"), ("outfit", "Outfit"), ("plus jakarta", "Plus Jakarta Sans"),
    ("lexend", "Lexend"), ("rubik", "Rubik"), ("urbanist", "Urbanist"), ("figtree", "Figtree"), ("manrope", "Manrope"),
    ("space grotesk", "Space Grotesk"), ("barlow condensed", "Oswald"), ("barlow", "Barlow"), ("kanit", "Kanit"),
    ("josefin", "Josefin Sans"), ("mulish", "Mulish"), ("archivo black", "Archivo Black"), ("archivo", "Archivo"),
    ("red hat", "Red Hat Display"), ("source sans", "Source Sans 3"), ("oswald", "Oswald"), ("syne", "Syne"),
    ("sora", "Sora"), ("unbounded", "Unbounded"), ("anton", "Anton"), ("bebas", "Bebas Neue"),
    ("playfair", "Playfair Display"), ("merriweather", "Merriweather"), ("lora", "Lora"),
    ("libre baskerville", "Libre Baskerville"), ("dm serif", "DM Serif Display"), ("cormorant", "Cormorant Garamond"),
    ("eb garamond", "EB Garamond"), ("crimson", "Crimson Pro"), ("fraunces", "Fraunces"), ("spectral", "Spectral"),
    ("noto serif", "Noto Serif"), ("prata", "Prata"), ("abril", "Abril Fatface"), ("cinzel", "Cinzel"),
    ("bitter", "Bitter"), ("roboto slab", "Roboto Slab"), ("zilla", "Zilla Slab"), ("arvo", "Arvo"),
    ("righteous", "Righteous"), ("bungee", "Bungee"), ("fredoka", "Fredoka"), ("comfortaa", "Comfortaa"),
    ("caveat", "Caveat"), ("kalam", "Kalam"), ("patrick hand", "Patrick Hand"), ("amatic", "Amatic SC"),
    ("indie flower", "Indie Flower"), ("permanent marker", "Permanent Marker"), ("pacifico", "Pacifico"),
    ("lobster", "Lobster"), ("dancing script", "Dancing Script"), ("great vibes", "Great Vibes"),
    ("sacramento", "Sacramento"), ("satisfy", "Satisfy"), ("space mono", "Space Mono"), ("courier", "Courier Prime"),
    # Faces the studio doesn't have: the nearest look.
    ("glacial", "Montserrat"), ("canva sans", "DM Sans"), ("open sauce", "Manrope"), ("arial", "Inter"),
    ("helvetica", "Inter"), ("libre franklin", "Work Sans"), ("garet", "Montserrat"), ("agrandir", "Syne"),
    ("telegraf", "Space Grotesk"), ("cooper hewitt", "Barlow"), ("pt serif", "Noto Serif"), ("ovo", "Lora"),
    ("the seasons", "Playfair Display"), ("texgyretermes", "Noto Serif"), ("times", "Noto Serif"),
    ("be vietnam", "Plus Jakarta Sans"), ("atkinson", "Lexend"), ("radley", "Lora"), ("tan", "DM Serif Display"),
    ("gotham", "Montserrat"), ("aileron", "Inter"), ("century gothic", "Urbanist"), ("itc avant", "Urbanist"),
    ("avant garde", "Urbanist"), ("heading now", "Archivo"), ("league spartan", "Montserrat"), ("now", "Montserrat"),
    ("brittany", "Great Vibes"), ("alice", "Lora"), ("horizon", "Unbounded"), ("more sugar", "Fredoka"),
)

_WEIGHTS = (
    ("extralight", 200), ("ultralight", 200), ("thin", 100), ("light", 300), ("semibold", 600), ("demibold", 600),
    ("extrabold", 800), ("ultrabold", 800), ("black", 900), ("heavy", 900), ("bold", 700), ("medium", 500),
)


def studio_font(family: str, serif: bool = False) -> str:
    name = family.lower().strip()
    for prefix, face in FONT_MAP:
        if name.startswith(prefix):
            return face
    if "condensed" in name or "narrow" in name:
        return "Oswald"
    return "Lora" if serif else "Inter"


def _weight(family: str, pdf_weight: int) -> int:
    name = family.lower().replace(" ", "").replace("-", "")
    for word, weight in _WEIGHTS:
        if word in name:
            return weight
    # pdfium's weight is often a stem width guess (264, 764...): only exact steps are trusted.
    return pdf_weight if 100 <= pdf_weight <= 900 and pdf_weight % 100 == 0 else 400


# --- Reading the PDF ------------------------------------------------------------------------

@dataclass
class _Run:
    path: tuple[int, ...]
    text: str
    size: float
    angle: float
    color: str
    family: str
    weight: int
    italic: bool
    u0: float
    u1: float
    v0: float
    v1: float
    base: float
    """Baseline position across the text direction."""


@dataclass
class _Line:
    runs: list[_Run]
    size: float
    angle: float

    @property
    def u0(self) -> float:
        return min(r.u0 for r in self.runs)

    @property
    def u1(self) -> float:
        return max(r.u1 for r in self.runs)

    @property
    def base(self) -> float:
        return sum(r.base for r in self.runs) / len(self.runs)

    @property
    def text(self) -> str:
        out = ""
        prev: _Run | None = None
        for run in sorted(self.runs, key=lambda r: r.u0):
            if prev is not None and out and not out.endswith(" ") and not run.text.startswith(" ") and run.u0 - prev.u1 > self.size * 0.5:
                out += " "
            out += run.text
            prev = run
        return re.sub(r"\s+", " ", out).strip()


@dataclass
class _Block:
    lines: list[_Line] = field(default_factory=list)
    decorations: list[tuple[int, ...]] = field(default_factory=list)


def _matrix(raw, handle):
    import pypdfium2 as pdfium

    m = raw.FS_MATRIX()
    raw.FPDFPageObj_GetMatrix(handle, m)
    return pdfium.PdfMatrix(m.a, m.b, m.c, m.d, m.e, m.f)


def _walk(page) -> Iterator[tuple[tuple[int, ...], Any, Any, Any]]:
    """Every object on the page at any depth: (path, handle, parent-to-page matrix, type)."""
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    def go(handles, parent, prefix):
        for i, handle in enumerate(handles):
            kind = raw.FPDFPageObj_GetType(handle)
            path = (*prefix, i)
            if kind == raw.FPDF_PAGEOBJ_FORM:
                inner = _matrix(raw, handle).multiply(parent)
                children = [raw.FPDFFormObj_GetObject(handle, k) for k in range(raw.FPDFFormObj_CountObjects(handle))]
                yield from go(children, inner, path)
            else:
                yield path, handle, parent, kind

    top = [raw.FPDFPage_GetObject(page.raw, i) for i in range(raw.FPDFPage_CountObjects(page.raw))]
    yield from go(top, pdfium.PdfMatrix(), ())


def _find(page, path: tuple[int, ...]):
    import pypdfium2.raw as raw

    if not path or path[0] >= raw.FPDFPage_CountObjects(page.raw):
        return None
    handle = raw.FPDFPage_GetObject(page.raw, path[0])
    for i in path[1:]:
        if raw.FPDFPageObj_GetType(handle) != raw.FPDF_PAGEOBJ_FORM or i >= raw.FPDFFormObj_CountObjects(handle):
            return None
        handle = raw.FPDFFormObj_GetObject(handle, i)
    return handle


def _bounds(raw, handle, parent) -> list[tuple[float, float]]:
    """The object's corners on the page (its own transform and every group's applied)."""
    quad = raw.FS_QUADPOINTSF()
    if raw.FPDFPageObj_GetType(handle) == raw.FPDF_PAGEOBJ_TEXT and raw.FPDFPageObj_GetRotatedBounds(handle, quad):
        corners = [(quad.x1, quad.y1), (quad.x2, quad.y2), (quad.x3, quad.y3), (quad.x4, quad.y4)]
    else:
        left, bottom, right, top = (ctypes.c_float() for _ in range(4))
        if not raw.FPDFPageObj_GetBounds(handle, left, bottom, right, top):
            return []
        corners = [(left.value, bottom.value), (right.value, bottom.value), (right.value, top.value), (left.value, top.value)]
    return [parent.on_point(x, y) for x, y in corners]


def _text_of(raw, handle, textpage) -> str:
    n = raw.FPDFTextObj_GetText(handle, textpage.raw, None, 0)
    if n <= 2:
        return ""
    buf = ctypes.create_string_buffer(n)
    raw.FPDFTextObj_GetText(handle, textpage.raw, ctypes.cast(buf, ctypes.POINTER(raw.FPDF_WCHAR)), n)
    return buf.raw[: n - 2].decode("utf-16-le", "ignore").replace("\x00", "").replace("\r", " ").replace("\n", " ")


def _font(raw, handle) -> tuple[str, int, bool, bool]:
    font = raw.FPDFTextObj_GetFont(handle)
    if not font:
        return "", 400, False, False
    n = raw.FPDFFont_GetFontName(font, None, 0)
    buf = ctypes.create_string_buffer(max(n, 1))
    raw.FPDFFont_GetFontName(font, buf, n)
    family = buf.value.decode("utf-8", "ignore").split("+")[-1]
    flags = raw.FPDFFont_GetFlags(font)
    angle = ctypes.c_int()
    italic = bool(flags & (1 << 6)) or (raw.FPDFFont_GetItalicAngle(font, angle) and angle.value != 0) or "italic" in family.lower()
    serif = bool(flags & (1 << 1))
    return family, raw.FPDFFont_GetWeight(font), bool(italic), serif


def _runs(page) -> tuple[list[_Run], dict[str, bool]]:
    import pypdfium2.raw as raw

    textpage = page.get_textpage()
    runs: list[_Run] = []
    serif: dict[str, bool] = {}
    for path, handle, parent, kind in _walk(page):
        if kind != raw.FPDF_PAGEOBJ_TEXT:
            continue
        text = _text_of(raw, handle, textpage)
        if not text:
            continue
        full = _matrix(raw, handle).multiply(parent)
        scale = math.hypot(full.a, full.b)
        size = ctypes.c_float()
        raw.FPDFTextObj_GetFontSize(handle, size)
        r, g, b, a = (ctypes.c_uint() for _ in range(4))
        raw.FPDFPageObj_GetFillColor(handle, r, g, b, a)
        if a.value == 0:
            continue
        angle = math.degrees(math.atan2(full.b, full.a))
        rad = math.radians(round(angle))
        corners = _bounds(raw, handle, parent)
        if not corners:
            continue
        us = [x * math.cos(rad) + y * math.sin(rad) for x, y in corners]
        vs = [-x * math.sin(rad) + y * math.cos(rad) for x, y in corners]
        family, weight, italic, is_serif = _font(raw, handle)
        serif[family] = is_serif
        runs.append(_Run(
            path=path, text=text, size=round(size.value * scale, 1), angle=round(angle), color=f"#{r.value:02X}{g.value:02X}{b.value:02X}",
            family=family, weight=weight, italic=italic, u0=min(us), u1=max(us), v0=min(vs), v1=max(vs),
            base=-full.e * math.sin(rad) + full.f * math.cos(rad),
        ))
    textpage.close()
    return runs, serif


def _lines(runs: list[_Run]) -> list[_Line]:
    """Runs of one style and baseline, split where a wide gap shows two separate texts."""
    lines: list[_Line] = []
    groups: dict[tuple[float, float], list[_Run]] = {}
    for run in runs:
        groups.setdefault((run.angle, round(run.size * 2) / 2), []).append(run)
    for (angle, size), items in groups.items():
        items.sort(key=lambda r: (-r.base, r.u0))
        rows: list[list[_Run]] = []
        for run in items:
            if rows and abs(rows[-1][0].base - run.base) < size * 0.35:
                rows[-1].append(run)
            else:
                rows.append([run])
        for row in rows:
            row.sort(key=lambda r: r.u0)
            current: list[_Run] = []
            for run in row:
                if current and run.u0 - max(r.u1 for r in current) > size * 1.6:
                    lines.append(_Line(current, size, angle))
                    current = []
                current.append(run)
            if current:
                lines.append(_Line(current, size, angle))
    return [line for line in lines if line.text]


def _blocks(lines: list[_Line]) -> list[_Block]:
    """Lines of one style stacked close together, overlapping side to side, are one block."""
    blocks: list[_Block] = []
    for line in sorted(lines, key=lambda ln: -ln.base):
        best, best_gap = None, None
        for block in blocks:
            last = block.lines[-1]
            if last.angle != line.angle or abs(last.size - line.size) > 0.6:
                continue
            gap = last.base - line.base
            overlap = min(last.u1, line.u1) - max(last.u0, line.u0)
            if 0 < gap < line.size * 1.9 and overlap > -line.size * 0.5 and (best_gap is None or gap < best_gap):
                best, best_gap = block, gap
        if best is None:
            blocks.append(_Block([line]))
        else:
            best.lines.append(line)
    return blocks


def _decorations(page, blocks: list[_Block], width: float, height: float) -> None:
    """Small marks inside a block's area (an underline, a highlight, a brush stroke): they
    go with the block's text, since new words won't line up with them."""
    import pypdfium2.raw as raw

    frames = []
    for block in blocks:
        line = block.lines[0]
        pad = line.size * 0.4
        u0 = min(ln.u0 for ln in block.lines) - pad
        u1 = max(ln.u1 for ln in block.lines) + pad
        v1 = block.lines[0].base + line.size + pad
        v0 = block.lines[-1].base - line.size * 0.4 - pad
        frames.append((math.radians(line.angle), u0, u1, v0, v1, (u1 - u0) * (v1 - v0)))
    for path, handle, parent, kind in _walk(page):
        if kind not in (raw.FPDF_PAGEOBJ_PATH, raw.FPDF_PAGEOBJ_IMAGE, raw.FPDF_PAGEOBJ_SHADING):
            continue
        corners = _bounds(raw, handle, parent)
        if not corners:
            continue
        xs, ys = [c[0] for c in corners], [c[1] for c in corners]
        area = (max(xs) - min(xs)) * (max(ys) - min(ys))
        if area > width * height * 0.15:
            continue
        cx, cy = sum(xs) / 4, sum(ys) / 4
        for block, (rad, u0, u1, v0, v1, frame_area) in zip(blocks, frames):
            u = cx * math.cos(rad) + cy * math.sin(rad)
            v = -cx * math.sin(rad) + cy * math.cos(rad)
            if u0 <= u <= u1 and v0 <= v <= v1 and area < frame_area * 0.5:
                block.decorations.append(path)
                break


def _align(block: _Block, page_width: float) -> str:
    lines = block.lines
    size = lines[0].size
    if len(lines) == 1:
        centre = (lines[0].u0 + lines[0].u1) / 2
        return "center" if lines[0].angle == 0 and abs(centre - page_width / 2) < page_width * 0.03 else "left"
    spread = {
        "left": max(ln.u0 for ln in lines) - min(ln.u0 for ln in lines),
        "right": max(ln.u1 for ln in lines) - min(ln.u1 for ln in lines),
        "center": max((ln.u0 + ln.u1) / 2 for ln in lines) - min((ln.u0 + ln.u1) / 2 for ln in lines),
    }
    best = min(spread, key=lambda k: spread[k])
    return best if spread[best] < size * 0.3 or best != "left" and spread["left"] > size * 0.5 else "left"


def _placeholder(block: _Block, page_index: int, number: int, width: float, height: float, serif: dict[str, bool]) -> dict:
    lines = block.lines
    first = lines[0]
    size = first.size
    rad = math.radians(first.angle)
    gaps = [a.base - b.base for a, b in zip(lines, lines[1:])]
    line_height = round(sorted(gaps)[len(gaps) // 2] / size, 2) if gaps else 1.2
    line_height = min(max(line_height, 0.8), 2.2)
    u0, u1 = min(ln.u0 for ln in lines), max(ln.u1 for ln in lines)
    # A CSS line box puts the baseline about half a line plus a third of the size from its
    # top; the box starts there so the first line lands where the design had it.
    top = first.base + size * (line_height / 2 + 0.33)
    box_height = size * line_height * len(lines)
    slack = size * 0.3
    x, y = (u0 - slack) * math.cos(rad) - top * math.sin(rad), (u0 - slack) * math.sin(rad) + top * math.cos(rad)

    chars: Counter[tuple[str, str, int, bool]] = Counter()
    for line in lines:
        for run in line.runs:
            chars[(run.color, run.family, run.weight, run.italic)] += max(len(run.text.strip()), 1)
    color, family, pdf_weight, italic = chars.most_common(1)[0][0]
    sample = "\n".join(line.text for line in lines)
    letters = re.sub(r"[^A-Za-z]", "", sample)
    return {
        "id": f"p{page_index + 1}-{number}",
        "role": "content",
        "name": "",
        "hint": "",
        "sample": sample,
        "max_chars": 0,
        "source": None,
        "x": round(x / width, 4),
        "y": round(1 - y / height, 4),
        "w": round((u1 - u0 + 2 * slack) / width, 4),
        "h": round(box_height / height, 4),
        "angle": -first.angle,
        "font": studio_font(family, serif.get(family, False)),
        "pdf_font": family,
        "weight": _weight(family, pdf_weight),
        "italic": italic,
        "size": round(size / width, 5),
        "line_height": line_height,
        "color": color,
        "align": _align(block, width),
        "uppercase": len(letters) >= 2 and letters.isupper(),
        "lines": len(lines),
        "remove_decorations": True,
        "runs": [list(r.path) for line in lines for r in line.runs],
        "decorations": [list(p) for p in block.decorations],
    }


# --- Roles and names --------------------------------------------------------------------------

_BRAND = re.compile(r"(^@)|(\bwww\.)|(\.(com|in|org|net|co|health|clinic)\b)|(reallygreatsite)|(\+?\d[\d\s-]{7,}\d)", re.I)
# The sample people and businesses design tools put in their templates: the doctor's name or
# the clinic's goes there.
_SAMPLE_PEOPLE = re.compile(
    r"^(harper russo|morgan maxwell|ketut susilo|claudia alves|olivia wilson|juliana silva|avery davis|"
    r"aaron loeb|lorna alvarado|hannah morales|daniel gallego|matt zhang|chidi eze|samira hadid|francois mercer|"
    r"benjamin shah|adeline palmerston|drew feig|estelle darcy|lars peeters|kai sato|yael amari|rufus stewart)$", re.I,
)
_SAMPLE_BUSINESSES = re.compile(
    r"^(salford ?& ?co\.?|paucek ?& ?lage|larana(,? inc\.?)?|borcelle|fauget|thynk unlimited|wardiere( inc\.?)?|"
    r"arowwai industries|rimberio|studio shodwe|liceria ?& ?co\.?|ingoude company|aldenaire ?& ?partners)$", re.I,
)
_PAGE_NUMBER = re.compile(r"^\W*\d{1,2}(\s*(/|of)\s*\d{1,2})?\W*$", re.I)


def _norm(text: str) -> str:
    return re.sub(r"\W+", " ", text).strip().lower()


def guess_roles(pages: list[list[dict]]) -> None:
    """First guess at each placeholder's role and name, for the admin to correct: text on
    most pages (a series label) and page numbers stay fixed, handles and sites are brand,
    the rest is content: the largest text on a page is its title, a long one its body."""
    seen: Counter[str] = Counter()
    for page in pages:
        for norm in {_norm(p["sample"]) for p in page}:
            seen[norm] += 1
    repeated = max(2, (len(pages) + 1) // 2)
    for page in pages:
        for p in page:
            text = p["sample"].strip()
            if _SAMPLE_PEOPLE.match(text):
                p["role"], p["source"] = "brand", "doctor_name"
            elif (_BRAND.search(text) and len(text) < 60) or _SAMPLE_BUSINESSES.match(text):
                p["role"], p["source"] = "brand", "clinic_name"
            elif _PAGE_NUMBER.match(text) or (
                # A short label on most pages (a series name, "SWIPE"), not a repeated paragraph.
                len(pages) > 2 and seen[_norm(text)] >= repeated and len(text) <= 40 and p["lines"] <= 2
            ):
                p["role"] = "fixed"
        content = sorted((p for p in page if p["role"] == "content"), key=lambda p: -p["size"])
        names: set[str] = set()
        for rank, p in enumerate(content):
            if rank == 0:
                name = "title"
            elif "body" not in names and (len(p["sample"]) > 60 or p["lines"] >= 3):
                name = "body"
            else:
                name = "text"
            base, n = name, 2
            while name in names:
                name, n = f"{base}_{n}", n + 1
            names.add(name)
            p["name"] = name
        for p in page:
            if p["role"] != "content":
                p["name"] = p["role"]
            p["max_chars"] = suggested_max_chars(p["sample"])
            p["hint"] = default_hint(p)


def suggested_max_chars(sample: str) -> int:
    return max(12, min(400, round(len(sample) * 1.15)))


def default_hint(p: dict) -> str:
    lines = p["lines"]
    shape = f"{lines} line{'s' if lines > 1 else ''}"
    caps = ", shown in capitals" if p["uppercase"] else ""
    return f"in place of the design's sample \"{p['sample'].replace(chr(10), ' ')}\" ({shape}{caps})"


# --- Detection and drawing ----------------------------------------------------------------------

def detect(data: bytes) -> tuple[list[list[dict]], tuple[float, float]]:
    """Every page's placeholders, with roles guessed, and the first page's size in points."""
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(data)
    try:
        pages: list[list[dict]] = []
        size = pdf[0].get_size()
        for index in range(len(pdf)):
            page = pdf[index]
            width, height = page.get_size()
            runs, serif = _runs(page)
            blocks = _blocks(_lines(runs))
            _decorations(page, blocks, width, height)
            found = [_placeholder(b, index, n, width, height, serif) for n, b in enumerate(blocks, start=1)]
            found.sort(key=lambda p: (p["y"], p["x"]))  # reading order: top to bottom
            for n, p in enumerate(found, start=1):
                p["id"] = f"p{index + 1}-{n}"
            pages.append(found)
        guess_roles(pages)
        return pages, size
    finally:
        pdf.close()


def _jpeg(image: Image.Image) -> bytes:
    if image.width > PAGE_WIDTH:
        image = image.resize((PAGE_WIDTH, round(image.height * PAGE_WIDTH / image.width)), Image.Resampling.LANCZOS)
    if image.mode != "RGB":
        background = Image.new("RGB", image.size, "white")
        background.paste(image, mask=image.getchannel("A") if "A" in image.getbands() else None)
        image = background
    out = io.BytesIO()
    image.save(out, "JPEG", quality=88, optimize=True)
    return out.getvalue()


def render(data: bytes, pages: list[list[dict]] | None = None) -> list[bytes]:
    """The PDF's pages as 1080px-wide JPEGs. With `pages` (the placeholders), each page is
    drawn without its content and brand text (and their marks): the slide backgrounds.
    Without, as designed: the previews."""
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    pdf = pdfium.PdfDocument(data)
    try:
        out = []
        for index in range(len(pdf)):
            page = pdf[index]
            for p in (pages[index] if pages and index < len(pages) else []):
                if p["role"] == "fixed":
                    continue
                hidden = p["runs"] + (p["decorations"] if p.get("remove_decorations", True) else [])
                for path in hidden:
                    handle = _find(page, tuple(path))
                    if handle is not None:
                        raw.FPDFPageObj_Transform(handle, 1, 0, 0, 1, _HIDE, _HIDE)
            width, _ = page.get_size()
            out.append(_jpeg(page.render(scale=PAGE_WIDTH / width).to_pil()))
        return out
    finally:
        pdf.close()


# --- What the admin sees and edits, what a slide stores ------------------------------------------

INTERNAL_KEYS = ("runs", "decorations")
ADMIN_ONLY_KEYS = ("sample", "hint", "max_chars", "remove_decorations", "pdf_font", "lines", *INTERNAL_KEYS)


def public(pages: list[list[dict]]) -> list[list[dict]]:
    """The placeholders without the PDF object paths."""
    return [[{k: v for k, v in p.items() if k not in INTERNAL_KEYS} for p in page] for page in pages]


def slide_box(p: dict, text: str) -> dict:
    """A placeholder as a slide stores it: where and how its words are drawn, and the words."""
    box = {k: v for k, v in p.items() if k not in ADMIN_ONLY_KEYS}
    box["text"] = text
    return box


def has_content(pages: list[list[dict]] | None) -> bool:
    return bool(pages) and any(p["role"] == "content" for page in pages for p in page)
