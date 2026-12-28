"""A4 landscape sales booklet. Requires PyMuPDF, ReportLab and optional TrueType fonts.

Compose revision-matched renders and an export_sales_views pack. Drawing crops retain
their physical scale; an oversized view is rejected rather than silently shrunk, except in a
visual-only booklet (no scale printed), where it may shrink by MAX_FIT_SHRINK at most and the
factor is recorded. Floor plans share one crop, so the building keeps its place on every page.
Colours, wording, type and logos come from a client profile (tetragon.client_profile); flags
override it.
"""

import argparse
import hashlib
import io
import json
import math
import re
import tempfile
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps
from reportlab import rl_config
from reportlab.lib.colors import HexColor, white
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from tetragon import brand, client_profile
from tetragon.sales_vectors import level_name

MM = 72 / 25.4
WIDTH, HEIGHT = 297 * MM, 210 * MM
# Renders go into the PDF as 4:4:4 JPEG at this quality (--jpeg-quality; 0 keeps them lossless):
# lossless 1920 x 1080 renders made each deck 35-38 MB, a seventh of that at 92 and visually the
# same. Binary streams: reportlab's ASCII85 adds a quarter to every image.
JPEG_QUALITY = 92
rl_config.useA85 = 0
# The wordmark's colour: the graphite of the mark (tetragon.brand).
BRAND = HexColor(brand.GRAPHITE)


def apply_profile(profile):
    """Take the deck's colours and wording from a client profile (tetragon.client_profile)."""
    global PANEL, ACCENT, COVER_FADE, COVER_RULE, COVER_NOTE, COVER_ARC
    global HERO_FADE, HERO_FADE_MAX, HERO_RULE, HERO_SOFT, TEXT, VISUAL_ONLY
    colors = profile["booklet"]["colors"]
    PANEL, ACCENT = HexColor(colors["panel"]), HexColor(colors["accent"])
    COVER_FADE = colors["cover_fade"]
    COVER_RULE, COVER_NOTE = HexColor(colors["cover_rule"]), HexColor(colors["cover_note"])
    COVER_ARC = HexColor(colors["cover_arc"])
    # The hero cover's fade: its colour and how opaque it gets under the text (1 hides the render).
    HERO_FADE, HERO_FADE_MAX = colors["hero_fade"], colors["hero_fade_max"]
    HERO_RULE, HERO_SOFT = HexColor(colors["hero_rule"]), HexColor(colors["hero_soft"])
    TEXT = profile["booklet"]["text"]
    VISUAL_ONLY = TEXT["visual_only"]


apply_profile(client_profile.load(client_profile.NEUTRAL))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def scale_label(args, view):
    """Visual-only sales pages name no scale: nothing on them is to be measured."""
    return VISUAL_ONLY if getattr(args, "visual_only", False) else f"1:{view['scale']}"


def validate_inputs(report, project, pack, renders, pack_dir):
    if project["revision"] != report["project_revision"] or project["id"] != report.get(
        "project_id", project["id"]
    ):
        raise ValueError("Project snapshot identity or revision differs from build report")
    if (
        pack["schema_version"] != 1
        or pack["build_id"] != report["build_id"]
        or pack["project_id"] != project["id"]
        or pack["project_revision"] != project["revision"]
        or pack["source_project_sha256"] != digest(Path(report["directory"]) / "project.json")
        or pack["source_fcstd_sha256"] != digest(Path(report["directory"]) / "building.FCStd")
    ):
        raise ValueError("Sales view pack does not match the immutable build")
    for view in pack["views"]:
        path = (pack_dir / view["file"]).resolve()
        if not path.is_relative_to(pack_dir.resolve()) or digest(path) != view["sha256"]:
            raise ValueError("Sales view file containment or hash check failed")
    for render in renders:
        if (
            render["build_id"] != report["build_id"]
            or render["project_revision"] != project["revision"]
            or render["project_id"] != project["id"]
            or digest(Path(render["image"])) != render["image_sha256"]
        ):
            raise ValueError("Render provenance or image hash does not match the build")


def ink_rect(page):
    rects = []
    for path in page.get_drawings():
        rect = pymupdf.Rect(path["rect"])
        if rect.width <= 0 and rect.height <= 0:
            continue
        # A straight horizontal or vertical line has a zero-area box; pad it by half its
        # stroke so lines alone (e.g. a balcony drawn as deck, frame and railing lines) count.
        pad = max((path.get("width") or 0) / 2, 0.05)
        rects.append(rect + (-pad, -pad, pad, pad) if rect.is_empty else rect)
    rects += [pymupdf.Rect(b[:4]) for b in page.get_text("blocks")]
    for image in page.get_images():
        rects.extend(page.get_image_rects(image[0]))
    if not rects:
        raise ValueError("Sales drawing is blank")
    bounds = pymupdf.Rect(rects[0])
    for rect in rects[1:]:
        bounds |= rect
    if not all(math.isfinite(v) for v in bounds):
        raise ValueError("Sales drawing bounds must be finite")
    return (bounds + (-1.5 * MM, -1.5 * MM, 1.5 * MM, 1.5 * MM)) & page.rect


MAX_FIT_SHRINK = 0.85  # the least factor a visual-only page may shrink a drawing by to fit


def placement(clip, area):
    return fitted_placement(clip, area, fit=False)[0]


def fitted_placement(clip, area, fit):
    """The clip centred in the area at its scale, or, on a visual-only page (fit), shrunk to fit
    by at most MAX_FIT_SHRINK; returns the destination and the factor."""
    factor = min(1.0, area.width / clip.width, area.height / clip.height)
    if factor < 1 and (not fit or factor < MAX_FIT_SHRINK):
        raise ValueError(
            "Drawing exceeds A4 sales area at its stated scale; export at a larger denominator"
        )
    width, height = clip.width * factor, clip.height * factor
    x = area.x0 + (area.width - width) / 2
    y = area.y0 + (area.height - height) / 2
    return pymupdf.Rect(x, y, x + width, y + height), factor


def shared_plan_clips(views, clips, pages, origins=None):
    """Floor plans (non-detail plans on same-sized sheets, so in one frame) share one crop, so the
    building sits in the same place on every floor's page. With each sheet's model origin (as
    fractions of the sheet, from the pack) and one scale, the crop is shared in model terms, which
    also absorbs sheets that centre their drawings differently; otherwise in sheet terms."""
    floor = [v for v in views if v["kind"] == "plan" and not v["detail"]]
    ids = [v["id"] for v in floor]
    shared = dict(clips)
    if len(ids) < 2 or len({tuple(pages[i]) for i in ids}) != 1:
        return shared
    if origins and any(origins.get(i) for i in ids):
        if len({v.get("scale") for v in floor}) != 1:
            return shared
        # Align the pages that know their model origin; a page without one (a roof plan painted
        # in sheet terms) keeps its own crop.
        ids = [i for i in ids if origins.get(i)]
        offsets = {
            i: (origins[i][0] * pages[i].width, origins[i][1] * pages[i].height) for i in ids
        }
    else:
        offsets = {i: (0.0, 0.0) for i in ids}
    if len(ids) < 2:
        return shared
    union = None
    for i in ids:
        dx, dy = offsets[i]
        rect = pymupdf.Rect(clips[i]) + (-dx, -dy, -dx, -dy)
        union = rect if union is None else union | rect
    for i in ids:
        dx, dy = offsets[i]
        shared[i] = pymupdf.Rect(union) + (dx, dy, dx, dy)
    return shared


def register_fonts(directory, family=None):
    """Regular, bold and light faces: `family`'s TTFs in `directory`, or without a family the one
    family there; Helvetica without a directory."""
    if directory is None:
        return ("Helvetica", "Helvetica-Bold", "Helvetica")
    if family is None:
        found = sorted(p.name.removesuffix("-Regular.ttf") for p in directory.glob("*-Regular.ttf"))
        if len(found) != 1:
            raise ValueError(
                f"Font directory holds {len(found)} families; name one with font.family in the profile"
            )
        family = found[0]
    family = family.replace(" ", "")
    names = []
    for weight in ("Regular", "Bold", "Light"):
        name = "Sales" + family + weight
        pdfmetrics.registerFont(TTFont(name, str(directory / f"{family}-{weight}.ttf")))
        names.append(name)
    return tuple(names)


def text(c, x, y, value, font, size, color, maximum=None, align="left"):
    if maximum:
        size = min(size, size * maximum / max(1, pdfmetrics.stringWidth(value, font, size)))
    if size < 6:
        raise ValueError("Text does not fit the sales layout")
    c.setFont(font, size)
    c.setFillColor(color)
    method = {"left": c.drawString, "right": c.drawRightString, "center": c.drawCentredString}[
        align
    ]
    method(x, HEIGHT - y, value)


def wordmark(c, fonts, dark=False, panel=False, logo=None):
    if logo is not None:
        with Image.open(logo) as source:
            width = 42 * MM
            height = width * source.height / source.width
            x, y = WIDTH - 14 * MM - width, 16 * MM
            if panel:
                c.setFillColor(PANEL)
                c.roundRect(x - 9, HEIGHT - y - 8, width + 18, height + 16, 5, fill=1, stroke=0)
            c.drawImage(ImageReader(source), x, HEIGHT - y, width, height, mask="auto")
        return
    regular, bold, light = fonts
    size, word = 16, "TETRAGON"
    mark, gap = size * 1.05, size * 0.4
    total = mark + gap + pdfmetrics.stringWidth(word, bold, size)
    x, y = WIDTH - 14 * MM - total, 16 * MM
    if panel:
        c.setFillColor(PANEL)
        c.roundRect(x - 9, HEIGHT - y - 8, total + 18, 30, 5, fill=1, stroke=0)
    # The mark sits on the cap line, its foot just below the baseline.
    tetragon_mark(c, x, HEIGHT - y + size * 0.89, mark)
    text(c, x + mark + gap, y, word, bold, size, white if dark else BRAND)


def tetragon_mark(c, x, top, size):
    """The Tetragon mark (tetragon.brand) with its top-left corner at (x, top) in page points."""
    scale = size / 1024
    c.setFillColor(HexColor(brand.GRAPHITE))
    radius = brand.CORNER * scale
    c.roundRect(x, top - size, size, size, radius, fill=1, stroke=0)
    for face, shape in brand.FACES:
        c.setFillColor(HexColor(brand.COLOURS[face]))
        path = c.beginPath()
        (x0, y0), *rest = shape
        path.moveTo(x + x0 * scale, top - y0 * scale)
        for px, py in rest:
            path.lineTo(x + px * scale, top - py * scale)
        path.close()
        c.drawPath(path, fill=1, stroke=0)


def footer(c, fonts, caption, right):
    c.setFillColor(PANEL)
    c.rect(0, 0, WIDTH, 5 * MM, fill=1, stroke=0)
    c.setFillColor(ACCENT)
    p = c.beginPath()
    p.moveTo(0, 0)
    p.lineTo(46 * MM, 0)
    p.lineTo(46 * MM, 3.5 * MM)
    p.curveTo(46 * MM, 6 * MM, 44.5 * MM, 7.5 * MM, 42 * MM, 7.5 * MM)
    p.lineTo(0, 7.5 * MM)
    p.close()
    c.drawPath(p, fill=1, stroke=0)
    available = WIDTH - 70 * MM - pdfmetrics.stringWidth(right, fonts[0], 6.7)
    text(c, 51 * MM, HEIGHT - 1.6 * MM, caption, fonts[1], 7.5, white, maximum=available)
    text(c, WIDTH - 14 * MM, HEIGHT - 1.6 * MM, right, fonts[0], 6.7, white, align="right")


def image(c, path, rect, cover=False):
    with Image.open(path) as source:
        source = source.convert("RGB")
        if cover:
            source = ImageOps.fit(source, (1684, 780), centering=(0.5, 0.2))
            # Bake one continuous fade into the cover image. Separate translucent
            # vector strips leave hairline seams in some PDF rasterizers.
            mask = Image.new("L", (1, source.height))
            mask.putdata(
                [
                    round(255 * max(0, (y / (source.height - 1) - 0.73) / 0.27) ** 1.3)
                    for y in range(source.height)
                ]
            )
            source = Image.composite(
                Image.new("RGB", source.size, COVER_FADE), source, mask.resize(source.size)
            )
            c.drawImage(photo(source), rect.x0, HEIGHT - rect.y1, rect.width, rect.height)
        else:
            factor = min(rect.width / source.width, rect.height / source.height)
            w, h = source.width * factor, source.height * factor
            c.drawImage(
                photo(source),
                rect.x0 + (rect.width - w) / 2,
                HEIGHT - rect.y0 - (rect.height + h) / 2,
                w,
                h,
            )


def photo(source):
    """A render (or a picture made from one) for drawImage: a 4:4:4 JPEG at JPEG_QUALITY, which
    reportlab embeds as it is (DCTDecode); lossless when JPEG_QUALITY is 0. Logos keep their alpha
    and are drawn lossless."""
    if not JPEG_QUALITY:
        return ImageReader(source)
    data = io.BytesIO()
    source.convert("RGB").save(data, "JPEG", quality=JPEG_QUALITY, subsampling=0, optimize=True)
    data.seek(0)
    return ImageReader(data)


def make_frame(callback):
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=(WIDTH, HEIGHT), pageCompression=1, pdfVersion=(1, 4))
    callback(c)
    c.showPage()
    c.save()
    return pymupdf.open(stream=buffer.getvalue(), filetype="pdf")


def cover_page(c, args, project, render, fonts):
    minimal = getattr(args, "minimal", False)
    c.setFillColor(PANEL)
    c.rect(0, 0, WIDTH, HEIGHT, fill=1, stroke=0)
    image(c, Path(render["image"]), pymupdf.Rect(0, 0, WIDTH, 390), cover=True)
    wordmark(c, fonts, dark=True, panel=True, logo=getattr(args, "logo_light", None))
    text(
        c,
        16 * MM,
        147 * MM,
        TEXT["kicker_minimal"] if minimal else TEXT["kicker"],
        fonts[1],
        8.5,
        ACCENT,
    )
    text(c, 16 * MM, 160 * MM, args.title, fonts[1], 28, white, maximum=137 * MM)
    text(c, 16 * MM, 169 * MM, args.subtitle, fonts[2], 10.5, white, maximum=137 * MM)
    count = sum(e["kind"] == "balcony" for e in project["elements"])
    fields = [
        (TEXT["case_number"], args.case_number),
        (TEXT["date"], args.date),
        (TEXT["scope"], TEXT["scope_value"].format(count=count)),
        (TEXT["revision"], args.revision)
        if getattr(args, "revision", "")
        else (TEXT["storeys"], TEXT["storeys_value"].format(count=len(project["storeys"]))),
        (TEXT["company"], args.company)
        if getattr(args, "company", "")
        else (TEXT["prepared_by"], TEXT["prepared_by_value"]),
        (TEXT["basis"], args.status),
    ]
    if minimal:
        fields = fields[:4]
    for i, (label, value) in enumerate(fields):
        x, y = (166 if i % 2 == 0 else 224) * MM, (147 + 12.5 * (i // 2)) * MM
        text(c, x, y, label, fonts[1], 6.8, ACCENT)
        text(c, x, y + 5 * MM, value, fonts[0], 10.5, white, maximum=55 * MM)
    c.setStrokeColor(COVER_RULE)
    c.setLineWidth(0.5)
    for y in (155,) if minimal else (155, 167.5):
        c.line(166 * MM, HEIGHT - y * MM, 283 * MM, HEIGHT - y * MM)
    text(c, 16 * MM, 197 * MM, args.note, fonts[0], 7, COVER_NOTE, maximum=250 * MM)
    c.setStrokeColor(COVER_ARC)
    c.setLineWidth(3)
    c.arc(199 * MM, -46 * MM, 335 * MM, 17 * MM, 14, 157)


HERO_VARIANTS = ("bottom", "band", "left")
HERO_DEFAULT = "bottom"  # the user's choice, 2026-11-19
HERO_TITLE_SIZE = 32
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}")
PHONE = re.compile(r"\+?[0-9][0-9 ()-]{5,}[0-9]")


def contact_details(args):
    """The hero cover's sales contact. It is never invented: a missing or malformed detail fails."""
    for name in ("sales_person", "sales_email", "sales_phone"):
        setattr(args, name, getattr(args, name).strip())
    if not args.hero_cover:
        if args.sales_person or args.sales_email or args.sales_phone or args.cover_only:
            raise ValueError(
                "--sales-person, --sales-email, --sales-phone and --cover-only apply only with "
                "--hero-cover"
            )
        return
    if not args.sales_person:
        raise ValueError("--hero-cover needs --sales-person: the sales person's real name")
    if not args.sales_email:
        raise ValueError("--hero-cover needs --sales-email: the contact e-mail address")
    if not EMAIL.fullmatch(args.sales_email):
        raise ValueError(f"--sales-email is not a valid e-mail address: {args.sales_email!r}")
    if args.sales_phone and not PHONE.fullmatch(args.sales_phone):
        raise ValueError(f"--sales-phone is not a phone number: {args.sales_phone!r}")


def building_box(frame):
    """The render report's building frame, Blender's camera view (u from the left, v up from
    the bottom), as an image box (x0, y0, x1, y1) from the top-left, clamped to the render."""
    u0, v0, u1, v1 = (min(max(v, 0.0), 1.0) for v in (frame or (0, 0, 1, 1)))
    return (u0, 1 - v1, u1, 1 - v0)


def hero_crop(size, frame, aspect, focus=0.5):
    """The largest box of the page's proportions in a render of `size`, so it is cut, never
    stretched. It keeps the building (`frame`, the render report's building box as fractions) and
    puts its centre at `focus` across the page where the cut leaves room."""
    w, h = size
    x0, y0, x1, y1 = building_box(frame)
    if w / h > aspect:
        cw = h * aspect
        left = (x0 + x1) / 2 * w - focus * cw
        if (x1 - x0) * w <= cw:
            left = min(max(left, x1 * w - cw), x0 * w)
        left = min(max(left, 0.0), w - cw)
        return (left, 0.0, left + cw, float(h))
    ch = w / aspect
    # A tall render loses street first and keeps a little sky over the roof.
    top = y0 * h - 0.06 * ch
    if (y1 - y0) * h <= ch:
        top = min(max(top, y1 * h - ch), y0 * h)
    top = min(max(top, 0.0), h - ch)
    return (0.0, top, float(w), top + ch)


def smoothstep(a, b, t):
    x = min(max((t - a) / (b - a), 0.0), 1.0)
    return x * x * (3 - 2 * x)


def hero_raster(path, frame, variant, fade):
    """The render cut to the page and faded into HERO_FADE, as one raster: separate translucent
    vector strips leave hairline seams in some PDF rasterizers. `fade` is where the text starts,
    as a fraction of the page from the top ("bottom", "band") or from the left ("left")."""
    with Image.open(path) as source:
        source = source.convert("RGB")
        box = hero_crop(source.size, frame, WIDTH / HEIGHT, 0.64 if variant == "left" else 0.5)
        roof = building_box(frame)[1] * source.height if frame else 0.0
        source = source.crop(tuple(round(v) for v in box))
    w, h = source.size
    if variant == "left":
        ramp = [0.97 * (1 - smoothstep(fade + 0.01, fade + 0.25, x / (w - 1))) for x in range(w)]
        mask = Image.new("L", (w, 1))
    else:
        # Lift the render into the sky over the roof, keeping 8 % of it and rising 12 % at most,
        # so less of the building's foot goes under the text.
        rise = round(h * max(0.0, min((roof - box[1]) / h - 0.08, 0.12, 1 - fade)))
        lifted = Image.new("RGB", (w, h), HERO_FADE)
        lifted.paste(source.crop((0, rise, w, h)), (0, 0))
        if rise:
            # The strip the lift leaves continues the render's bottom row, so the see-through
            # fade covers it like the rest; a solid fill there showed as a band.
            lifted.paste(source.crop((0, h - 1, w, h)).resize((w, rise)), (0, h - rise))
        source = lifted
        if variant == "band":
            ramp = [smoothstep(fade - 0.09, fade, y / (h - 1)) for y in range(h)]
        else:
            ramp = [
                HERO_FADE_MAX * smoothstep(fade - 0.26, fade, y / (h - 1)) ** 1.3 for y in range(h)
            ]
        mask = Image.new("L", (1, h))
    mask.putdata([round(255 * a) for a in ramp])
    return Image.composite(Image.new("RGB", (w, h), HERO_FADE), source, mask.resize((w, h)))


def tracked(c, x, y, value, font, size, color, align="left"):
    """A capitals label with open letter spacing. 0.08 em stays below the gap at which PyMuPDF
    reads the letters as separate words, so the label extracts as one word."""
    space = 0.08 * size
    width = pdfmetrics.stringWidth(value, font, size) + space * (len(value) - 1)
    c.setFont(font, size)
    c.setFillColor(color)
    c.drawString(x - width if align == "right" else x, HEIGHT - y, value, charSpace=space)
    return width


def fitted_lines(value, font, size, measure, lines=1):
    """`value` at `size`, or broken over up to `lines` balanced lines, shrunk only as far as it
    must be to fit `measure`; text() rejects anything below 6 pt."""
    best = ([value], min(size, size * measure / max(1, pdfmetrics.stringWidth(value, font, size))))
    words = value.split()
    if lines > 1 and best[1] < 0.8 * size and len(words) > 1:
        splits = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
        pair = min(splits, key=lambda p: max(pdfmetrics.stringWidth(s, font, size) for s in p))
        wide = max(pdfmetrics.stringWidth(s, font, size) for s in pair)
        if min(size, size * measure / wide) > best[1]:
            best = (list(pair), min(size, size * measure / wide))
    return best


def hero_cover(c, args, project, render, fonts):
    """The deck's front page: the overview render full bleed, fading into the profile's colour,
    which carries the logo, title, address, case number, date and the sales contact. No revision:
    the client asked for it off the front page (2026-11-20); the drawing pages' footers keep it."""
    regular, bold, light = fonts
    variant, left = args.hero_cover, args.hero_cover == "left"
    margin, gap = 0.055 * WIDTH, 0.035 * WIDTH
    label_size, value_size = 7, 11.5
    logo = getattr(args, "logo_light", None)
    logo_width = 0.15 * WIDTH
    measure = 0.30 * WIDTH if left else WIDTH - 2 * margin - logo_width - 0.06 * WIDTH
    kicker = TEXT["kicker_minimal"] if getattr(args, "minimal", False) else TEXT["kicker"]
    title, title_size = fitted_lines(args.title, bold, HERO_TITLE_SIZE, measure, 2 if left else 1)
    address, address_size = fitted_lines(
        args.address or args.subtitle, light, 13, measure, 2 if left else 1
    )
    case = [(TEXT["case_number"], args.case_number), (TEXT["date"], args.date)]
    contact = [(TEXT["sales_person"], args.sales_person), (TEXT["contact"], args.sales_email)]
    if args.sales_phone:
        contact.append((TEXT["phone"], args.sales_phone))

    def width(field, size):
        label, value = field
        tracking = 0.08 * label_size * (len(label) - 1)
        return max(
            pdfmetrics.stringWidth(value, regular, size),
            pdfmetrics.stringWidth(label, bold, label_size) + tracking,
        )

    if left:
        # One column: the case on one row, the contact on the next, each label over its value.
        rows = [case, contact[:2]] + ([contact[2:]] if len(contact) > 2 else [])
        for row in rows:
            room = (measure - gap * (len(row) - 1)) / len(row)
            widest = max(width(f, value_size) for f in row)
            value_size = min(value_size, value_size * room / widest)
        baseline = HEIGHT - 0.085 * HEIGHT
        row_y = [baseline - 36 * (len(rows) - 1 - i) for i in range(len(rows))]
        top_values = row_y[0]
    else:
        # The case at the left, the contact at the right, on one row.
        fields = case + contact
        need = sum(width(f, value_size) for f in fields) + gap * len(fields)
        value_size = min(value_size, value_size * (WIDTH - 2 * margin) / need)
        baseline = top_values = HEIGHT - 0.06 * HEIGHT
    rule = top_values - value_size - 4 - label_size - 11
    address_y = rule - 14.5 - (len(address) - 1) * address_size * 1.25
    title_y = address_y - address_size - 9 - (len(title) - 1) * title_size * 1.15
    kicker_y = title_y - title_size * 0.75 - 12
    # Across the page the text keeps to the band under the building: no kicker over the title.
    fade = (margin + measure) / WIDTH if left else (title_y - title_size * 0.75 - 16) / HEIGHT
    frame = (render.get("framing") or {}).get("building", {}).get("frame")
    hero = hero_raster(Path(render["image"]), frame, variant, fade)
    c.drawImage(photo(hero), 0, 0, WIDTH, HEIGHT)
    if left:
        tracked(c, margin, kicker_y, kicker, bold, 8, ACCENT)
    for i, line in enumerate(title):
        text(c, margin, title_y + i * title_size * 1.15, line, bold, title_size, white)
    for i, line in enumerate(address):
        y = address_y + i * address_size * 1.25
        text(c, margin, y, line, light, address_size, HERO_SOFT, maximum=measure)
    c.setStrokeColor(HERO_RULE)
    c.setLineWidth(0.6)
    c.line(margin, HEIGHT - rule, margin + measure if left else WIDTH - margin, HEIGHT - rule)

    def field(x, y, label, value, align="left"):
        tracked(c, x, y - value_size - 4, label, bold, label_size, ACCENT, align=align)
        text(c, x, y, value, regular, value_size, white, align=align)
        return width((label, value), value_size)

    if left:
        for row, y in zip(rows, row_y, strict=True):
            for i, (label, value) in enumerate(row):
                field(margin + i * (measure + gap) / len(row), y, label, value)
    else:
        x = margin
        for label, value in case:
            x += field(x, baseline, label, value) + gap
        x = WIDTH - margin
        for label, value in reversed(contact):
            x -= field(x, baseline, label, value, align="right") + gap
    if logo is not None:
        with Image.open(logo) as source:
            height = logo_width * source.height / source.width
            if left:
                x, y = margin, 0.085 * HEIGHT + height
            else:
                x, y = WIDTH - margin - logo_width, title_y + (len(title) - 1) * title_size * 1.15
            c.drawImage(ImageReader(source), x, HEIGHT - y, logo_width, height, mask="auto")
    else:
        wordmark(c, fonts, dark=True)


def drawing_frame(c, args, view, destination, page_number, fonts, level=None):
    if getattr(args, "simple", False):
        wordmark(c, fonts, logo=args.logo_dark)
        # A floor plan's title is its level (stue, 1. sal, ...), always top left where every
        # page title sits; the drawing carries none (user, 2026-11-23).
        title = level or view["title"].split(" - ")[0]
        text(c, 14 * MM, 19 * MM, title, fonts[1], 14, HexColor("#222222"))
        caption = " · ".join(filter(None, [args.case_number, args.title, args.address]))
        text(
            c, 14 * MM, HEIGHT - 5 * MM, caption, fonts[0], 7, HexColor("#555555"), maximum=190 * MM
        )
        issue = " · ".join(
            filter(None, [args.revision, args.date, scale_label(args, view), f"{page_number:02}"])
        )
        text(
            c,
            WIDTH - 14 * MM,
            HEIGHT - 5 * MM,
            issue,
            fonts[0],
            7,
            HexColor("#555555"),
            align="right",
        )
        return
    minimal = getattr(args, "minimal", False)
    wordmark(c, fonts, logo=getattr(args, "logo_dark", None))
    title = view["title"] if view["detail"] else view["title"].split(" - ")[0]
    title_y = destination.y0 - 7 * MM
    if view["kind"] == "plan" and not view["detail"]:
        width = pdfmetrics.stringWidth(title, fonts[1], 20) + 5 * MM
        c.setStrokeColor(HexColor("#999999"))
        c.setLineWidth(0.35)
        c.rect(destination.x0, HEIGHT - title_y - 3 * MM, width, 12 * MM, fill=0, stroke=1)
        text(c, destination.x0 + 2 * MM, title_y, title, fonts[1], 20, HexColor("#111111"))
    else:
        text(
            c,
            WIDTH / 2,
            title_y,
            title,
            fonts[0],
            21,
            HexColor("#111111"),
            maximum=250 * MM,
            align="center",
        )
    notes = [] if minimal else list(view["notes"])
    if view["party_lines"] and not minimal:
        notes = [TEXT["party_lines"]] + notes
    if len(notes) > 3:
        raise ValueError("Sales page has more than three notes; consolidate them before export")
    for i, note in enumerate(notes):
        text(
            c,
            16 * MM,
            (192 + i * 3.4) * MM,
            note,
            fonts[0],
            6.8,
            HexColor("#666666"),
            maximum=265 * MM,
        )
    caption = " · ".join(
        filter(None, [args.case_number, args.title, getattr(args, "address", ""), view["title"]])
    )
    if minimal:
        caption = " · ".join(
            filter(None, [args.case_number, getattr(args, "address", "") or args.title])
        )
    issue = " · ".join(filter(None, [getattr(args, "revision", ""), args.date]))
    right = "  |  ".join(
        filter(
            None,
            [issue, "" if minimal else args.status, scale_label(args, view), f"{page_number:02}"],
        )
    )
    footer(c, fonts, caption, right)


def plan_label_clearance(page, destination):
    """Check selectable labels at final scale, including rotated dimension strings.

    Use the separating axes of the two text boxes. A gap of 0.6 mm leaves space for
    two 0.3 mm halos. Outlined lettering has no searchable line and needs visual review.
    """
    from tetragon.label_collisions import overlap

    gap = 0.6 * MM
    lines = []
    # Otherwise consecutive dimensions on a shared baseline can become one number.
    flags = (pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES) | pymupdf.TEXT_PRESERVE_SPANS
    for block in page.get_text("dict", clip=destination, flags=flags)["blocks"]:
        for line in block.get("lines", []):
            value = "".join(span["text"] for span in line["spans"]).strip()
            if value:
                quad = pymupdf.recover_line_quad(line)
                corners = [tuple(p) for p in (quad.ul, quad.ur, quad.lr, quad.ll)]
                lines.append((quad.rect, value, corners))
    lines.sort(key=lambda item: item[0].x0)
    # ISO dimension ticks are isolated 2 x 2 mm diagonal strokes. Allow for
    # visual-only shrinkage, excluding longer leaders and filled hatching.
    ticks = []
    for path in page.get_drawings():
        if path["type"] != "s" or len(path["items"]) != 1 or path["items"][0][0] != "l":
            continue
        _, start, end = path["items"][0]
        dx, dy = abs(start.x - end.x), abs(start.y - end.y)
        if 1.6 * MM <= dx <= 2.25 * MM and abs(dx - dy) < 0.1:
            ticks.append((path["rect"], [tuple(start), tuple(end)], path["width"] / 2))
    hits = []
    for i, (rect, value, corners) in enumerate(lines):
        for bounds, segment, radius in ticks:
            margin = 0.3 * MM + radius
            if not rect.intersects(bounds + (-margin, -margin, margin, margin)):
                continue
            clearance = -overlap(corners, segment) - radius
            if clearance < 0.3 * MM:
                hits.append(
                    dict(a=value, b="dimension tick", clearance_mm=round(clearance / MM, 2))
                )
        for j in range(i + 1, len(lines)):
            other, label, points = lines[j]
            if other.x0 >= rect.x1 + gap:
                break
            if other.y0 >= rect.y1 + gap or rect.y0 >= other.y1 + gap:
                continue
            depth = overlap(corners, points)
            if depth > -gap:
                hits.append(dict(a=value, b=label, clearance_mm=round(-depth / MM, 2)))
    return hits


def main():
    global WIDTH, HEIGHT, JPEG_QUALITY
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build_report", type=Path)
    parser.add_argument("view_pack", type=Path)
    parser.add_argument("render_reports", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--strict-plan-labels",
        action="store_true",
        help="Stop before writing if selectable plan labels have less than 0.6 mm clearance",
    )
    parser.add_argument(
        "--profile",
        type=Path,
        help="Client profile JSON (default: $TETRAGON_PROFILE, else ~/.config/tetragon/profile.json, "
        "else Tetragon's neutral profile); the flags below override it",
    )
    parser.add_argument("--font-dir", type=Path, help="TTF directory (default: the profile's)")
    parser.add_argument("--logo-light", type=Path, help="Local PNG/JPEG logo for dark pages")
    parser.add_argument("--logo-dark", type=Path, help="Local PNG/JPEG logo for white pages")
    parser.add_argument("--company", help="Company on the cover (default: the profile's)")
    parser.add_argument("--address", default="")
    parser.add_argument("--revision", default="")
    parser.add_argument(
        "--simple",
        action="store_true",
        help="16:9 sales pages: renders, floorplans and facades only, without cover, sections, detail sheets or decorative frames",
    )
    parser.add_argument(
        "--minimal",
        action="store_true",
        help="Omit drawing explanations and repeated status text; retain the cover note and case details",
    )
    parser.add_argument("--title", required=True)
    parser.add_argument("--subtitle", required=True)
    parser.add_argument("--case-number", required=True)
    parser.add_argument("--date", required=True)
    parser.add_argument("--status", help="Status line (default: the profile's)")
    parser.add_argument("--note", help="Cover note (default: the profile's)")
    parser.add_argument(
        "--visual-only",
        action="store_true",
        help="Sales visualisation: no scales; needs views exported with --approximate-only",
    )
    parser.add_argument(
        "--jpeg-quality",
        type=int,
        default=JPEG_QUALITY,
        choices=range(0, 101),
        metavar="0-100",
        help=f"JPEG quality of the renders (4:4:4; default {JPEG_QUALITY}); 0 keeps them lossless",
    )
    parser.add_argument(
        "--hero-cover",
        nargs="?",
        const=HERO_DEFAULT,
        choices=HERO_VARIANTS,
        help="Front page: the first render full bleed, fading into the case details and sales "
        f"contact (default layout {HERO_DEFAULT}); needs --sales-person and --sales-email",
    )
    parser.add_argument("--sales-person", default="", help="Sales person named on the hero cover")
    parser.add_argument("--sales-email", default="", help="Contact e-mail on the hero cover")
    parser.add_argument("--sales-phone", default="", help="Optional phone on the hero cover")
    parser.add_argument(
        "--cover-only",
        action="store_true",
        help="Write only the hero cover, as the front page of a deck assembled from booklets",
    )
    args = parser.parse_args()
    JPEG_QUALITY = args.jpeg_quality
    profile = client_profile.load(args.profile)
    apply_profile(profile)
    booklet = profile["booklet"]
    for name, value in dict(
        company=booklet["company"], status=TEXT["status"], note=TEXT["note"]
    ).items():
        if getattr(args, name) is None:
            setattr(args, name, value)
    for name, value in dict(
        font_dir=booklet["font"]["directory"],
        logo_light=booklet["logos"]["light"],
        logo_dark=booklet["logos"]["dark"],
    ).items():
        if getattr(args, name) is None and value is not None:
            setattr(args, name, Path(value))
    contact_details(args)
    WIDTH, HEIGHT = (960, 540) if args.simple else (297 * MM, 210 * MM)
    if args.output.exists() or args.output.with_suffix(".json").exists():
        raise ValueError("Sales PDF already exists; use a new output filename")
    report = json.loads(args.build_report.read_text())
    project = json.loads((Path(report["directory"]) / "project.json").read_text())
    pack = json.loads((args.view_pack / "manifest.json").read_text())
    renders = [json.loads(p.read_text()) for p in args.render_reports]
    validate_inputs(report, project, pack, renders, args.view_pack)
    if args.visual_only and not pack.get("approximate_only"):
        raise ValueError("Visual-only sales PDFs need views exported with --approximate-only")
    branding = {}
    for name in ("logo_light", "logo_dark"):
        logo = getattr(args, name)
        if logo is not None:
            if not logo.is_file() or logo.stat().st_size > 16 * 1024 * 1024:
                raise ValueError("Logo must be a local image file of at most 16 MiB")
            with Image.open(logo) as source:
                if source.format not in ("PNG", "JPEG") or not (
                    0 < source.height / source.width <= 0.5
                ):
                    raise ValueError(
                        "Logo must be a horizontal PNG/JPEG, at most half as tall as wide"
                    )
                source.verify()
            branding[name] = {"file": logo.name, "sha256": digest(logo)}
    fonts = register_fonts(args.font_dir, booklet["font"]["family"])
    document = pymupdf.open()
    if args.hero_cover:
        document.insert_pdf(make_frame(lambda c: hero_cover(c, args, project, renders[0], fonts)))
    elif not args.simple:
        cover = make_frame(lambda c: cover_page(c, args, project, renders[0], fonts))
        document.insert_pdf(cover)
    labels = TEXT["render_captions"]
    for render in [] if args.cover_only else renders:

        def frame(c, render=render):
            if args.simple:
                # Preserve the full camera frame: do not crop a roof or balcony to fill a page.
                image(c, Path(render["image"]), pymupdf.Rect(0, 0, WIDTH, HEIGHT))
                wordmark(c, fonts, dark=True, logo=args.logo_light)
                return
            c.setFillColor(PANEL)
            c.rect(0, 0, WIDTH, HEIGHT, fill=1, stroke=0)
            wordmark(c, fonts, dark=True, logo=getattr(args, "logo_light", None))
            image(
                c, Path(render["image"]), pymupdf.Rect(15.5 * MM, 20.5 * MM, 281.5 * MM, 198 * MM)
            )
            view_name = render["options"]["view"]
            caption = labels.get(view_name, view_name.replace("_", " ").capitalize())
            if (
                render["options"].get("context") == "street"
                and render["options"]["view"] == "garden"
            ):
                caption = labels["garden_street"]
            caption = (
                " · ".join(filter(None, [args.address or args.title, caption]))
                if args.minimal
                else " · ".join(filter(None, [args.title, args.address, caption]))
            )
            issue = " · ".join(
                filter(
                    None,
                    [
                        args.case_number,
                        args.revision,
                        args.date,
                        "" if args.minimal else args.status,
                    ],
                )
            )
            text(c, 16 * MM, 205 * MM, caption, fonts[0], 7.5, white, maximum=145 * MM)
            text(
                c,
                WIDTH - 16 * MM,
                205 * MM,
                issue,
                fonts[0],
                6.5,
                white,
                maximum=115 * MM,
                align="right",
            )

        document.insert_pdf(make_frame(frame))
    placements = []
    # Keep overview sheets together, followed by balcony details and construction sections.
    ordered_views = sorted(
        pack["views"], key=lambda v: (v["detail"], v["detail"] and v["kind"] == "section")
    )
    if args.cover_only:
        ordered_views = []
    elif args.simple:
        ordered_views = [
            v for v in ordered_views if v["kind"] in ("plan", "elevation") and not v["detail"]
        ]
        if not ordered_views:
            raise ValueError("Simple sales pack needs at least one floorplan or facade")
    sources = {v["id"]: pymupdf.open(args.view_pack / v["file"]) for v in ordered_views}
    drawings = {d["id"]: d for d in project.get("drawings", [])}
    if any(len(source) != 1 for source in sources.values()):
        raise ValueError("Each sales view must contain exactly one PDF page")
    clips = shared_plan_clips(
        ordered_views,
        {i: ink_rect(source[0]) for i, source in sources.items()},
        {i: source[0].rect for i, source in sources.items()},
        {v["id"]: v.get("model_origin") for v in ordered_views},
    )
    for view in ordered_views:
        source, clip = sources[view["id"]], clips[view["id"]]
        # Tall floor plans share the header band horizontally with the wordmark.
        # Keep their printed scale and the full notes/footer reserve below.
        top_mm = 30 if view["kind"] == "plan" and not view["detail"] else 43
        area = (
            pymupdf.Rect(14 * MM, 22 * MM, WIDTH - 14 * MM, HEIGHT - 10 * MM)
            if args.simple
            else pymupdf.Rect(14 * MM, top_mm * MM, 283 * MM, 187 * MM)
        )
        dest, factor = fitted_placement(clip, area, fit=bool(args.visual_only))
        page = document.new_page(width=WIDTH, height=HEIGHT)
        page.show_pdf_page(dest, source, 0, clip=clip, keep_proportion=True)
        drawing = drawings.get(view["id"])
        level = level_name(drawing, project) if drawing is not None else None
        overlay = make_frame(
            lambda c, view=view, dest=dest, level=level: drawing_frame(
                c, args, view, dest, len(document), fonts, level=level
            )
        )
        page.show_pdf_page(page.rect, overlay, 0)
        placements.append(
            dict(
                view_id=view["id"],
                page=len(document),
                scale=view["scale"],
                source_clip_pt=list(clip),
                destination_pt=list(dest),
                factor=factor,
                source_sha256=view["sha256"],
            )
        )
        if view["kind"] == "plan":
            hits = plan_label_clearance(page, dest)
            placements[-1]["label_clearance"] = dict(count=len(hits), findings=hits[:20])
            if hits and args.strict_plan_labels:
                raise ValueError(f"{view['id']} plan label clearance: {hits[0]}")
    document.set_metadata(
        dict(
            title=TEXT["document_title"].format(title=args.title),
            author=booklet["author"],
            subject=args.note,
        )
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".sales-pdf-", dir=args.output.parent) as temp:
        staged = Path(temp) / "booklet.pdf"
        document.save(staged, garbage=4, deflate=True)
        staged.rename(args.output)
    result = dict(
        output=str(args.output.resolve()),
        sha256=digest(args.output),
        pages=len(document),
        project_id=project["id"],
        build_id=report["build_id"],
        project_revision=project["revision"],
        format="16:9 landscape, 960 x 540 pt" if args.simple else "A4 landscape",
        drawings=placements,
        render_ids=[r["render_id"] for r in renders],
        font=fonts[0],
        status=args.status,
        case_number=args.case_number,
        address=args.address,
        issue_date=args.date,
        revision_label=args.revision,
        company=args.company,
        branding=branding,
        minimal=args.minimal,
        simple=args.simple,
        visual_only=args.visual_only,
        jpeg_quality=args.jpeg_quality,
    )
    if args.hero_cover:
        result["hero_cover"] = dict(
            variant=args.hero_cover,
            render_id=renders[0]["render_id"],
            sales_person=args.sales_person,
            sales_email=args.sales_email,
            sales_phone=args.sales_phone,
            cover_only=args.cover_only,
        )
    args.output.with_suffix(".json").write_text(json.dumps(result, indent=2, ensure_ascii=False))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
