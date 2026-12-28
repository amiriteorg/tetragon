"""Constrained, secret-free, network-disabled PDF parser & bounded preview worker subprocess."""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any


# Hard-disable network socket creation inside this worker subprocess.
def _blocked_socket(*_args, **_kwargs):
    raise PermissionError("Network access is disabled in Tetragon's PDF worker")


def disable_network() -> None:
    """Replace socket constructors with blockers when running as an isolated worker process."""
    socket.socket = _blocked_socket  # type: ignore[assignment]
    socket.create_connection = _blocked_socket  # type: ignore[assignment]


HTML_MARKERS = (b"<!doctype html", b"<html", b"<head", b"<body", b"<title", b"<script")
ACTIVE_CONTENT_MARKERS = {
    b"/JavaScript": "embedded_javascript_ignored",
    b"/JS": "embedded_javascript_ignored",
    b"/OpenAction": "open_action_ignored",
    b"/AA": "additional_action_ignored",
    b"/Launch": "launch_action_ignored",
    b"/URI": "external_uri_action_ignored",
    b"/EmbeddedFiles": "embedded_files_ignored",
    b"/RichMedia": "rich_media_ignored",
}

MAX_STREAM_DECOMPRESSED_BYTES = 16_000_000
MAX_OBJECT_STREAM_BYTES = 64_000_000
MAX_PAGE_TEXT_CHARS = 50_000
MAX_TOOL_OUTPUT_BYTES = 64_000_000
RENDER_WORKERS = min(4, os.cpu_count() or 1)
A4_PT = [0.0, 0.0, 595.0, 842.0]

# A move to the right inside a TJ array, in thousandths of the font size, that reads as a space.
TJ_SPACE = -200.0


def _decode_pdf_literal(raw: bytes) -> str:
    """Decode a PDF literal string (inside parentheses) handling common escapes."""
    out = bytearray()
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch == 92 and i + 1 < n:  # backslash
            nxt = raw[i + 1]
            mapping = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12}
            if nxt in mapping:
                out.append(mapping[nxt])
                i += 2
            elif nxt in (ord("("), ord(")"), ord("\\")):
                out.append(nxt)
                i += 2
            elif 48 <= nxt <= 55:  # octal
                j = i + 1
                oct_digits = bytearray()
                while j < n and len(oct_digits) < 3 and 48 <= raw[j] <= 55:
                    oct_digits.append(raw[j])
                    j += 1
                out.append(int(oct_digits.decode("ascii"), 8) & 0xFF)
                i = j
            elif nxt in (10, 13):  # line continuation
                i += 2
                if nxt == 13 and i < n and raw[i] == 10:
                    i += 1
            else:
                out.append(nxt)
                i += 2
        else:
            out.append(ch)
            i += 1
    data = bytes(out)
    if data.startswith(b"\xfe\xff"):
        return data[2:].decode("utf-16-be", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1", errors="replace")


_TEXT_BLOCK = re.compile(rb"(?<![A-Za-z0-9])BT(?![A-Za-z0-9])")
_TEXT_TOKEN = re.compile(
    rb"[(<\[\]]|['\"]|(?<![A-Za-z0-9*])(?:TJ|Tj|ET)(?![A-Za-z0-9*])|[-+]?(?:\d+\.?\d*|\.\d+)"
)
# A font without a readable encoding shows glyph numbers, which come out as control characters.
_GLYPH_CODES = re.compile(r"[\x00-\x08\x0e-\x1f]")
_BRACKET = re.compile(rb"\\.|[()]", flags=re.DOTALL)


def _literal_end(data: bytes, start: int) -> int:
    """Where the literal string opened just before `start` closes (its bracket's index)."""
    depth = 1
    for match in _BRACKET.finditer(data, start):
        token = match.group()
        if token == b"(":
            depth += 1
        elif token == b")":
            depth -= 1
            if not depth:
                return match.start()
    return len(data)


def _hex_text(digits: bytes) -> str:
    digits = re.sub(rb"\s+", b"", digits)
    if not re.fullmatch(rb"[0-9A-Fa-f]{1,4096}", digits):
        return ""
    raw = bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode("ascii"))
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="replace")
    return raw.decode("latin-1", errors="replace")


def _extract_text_from_stream(stream_bytes: bytes) -> str:
    """The strings one content stream shows (Tj, TJ, ', \"), without those that are glyph codes."""
    chunks: list[str] = []
    pos = 0
    while block := _TEXT_BLOCK.search(stream_bytes, pos):
        pos = block.end()
        shown: list[str] = []
        in_array = False
        while token := _TEXT_TOKEN.search(stream_bytes, pos):
            pos = token.end()
            kind = token.group()
            if kind == b"(":
                end = _literal_end(stream_bytes, pos)
                shown.append(_decode_pdf_literal(stream_bytes[pos:end]))
                pos = end + 1
            elif kind == b"<":
                if stream_bytes[pos : pos + 1] == b"<":  # a dictionary, not a string
                    pos += 1
                    continue
                end = stream_bytes.find(b">", pos)
                if end < 0:
                    break
                shown.append(_hex_text(stream_bytes[pos:end]))
                pos = end + 1
            elif kind == b"[":
                shown, in_array = [], True
            elif kind == b"]":
                in_array = False
            elif kind in (b"Tj", b"TJ", b"'", b'"'):
                chunks.append("".join(shown))
                shown = []
            elif kind == b"ET":
                break
            elif in_array and float(kind) <= TJ_SPACE:
                shown.append(" ")
    text = " ".join(c.strip() for c in chunks if c.strip() and not _GLYPH_CODES.search(c))
    return re.sub(r"\s+", " ", text)[:MAX_PAGE_TEXT_CHARS]


def _parse_pdf_objects(raw: bytes) -> tuple[dict[int, bytes], list[bytes]]:
    """The PDF's numbered objects, those packed in object streams (PDF 1.5) included, and what
    those streams hold.

    Read in file order, so a later revision of an object replaces an earlier one."""
    objs: dict[int, bytes] = {}
    streams: list[bytes] = []
    budget = MAX_OBJECT_STREAM_BYTES
    for match in re.finditer(rb"(\d+)\s+\d+\s+obj\b(.*?)endobj\b", raw, flags=re.DOTALL):
        body = match.group(2)
        objs[int(match.group(1))] = body
        head = body[: body.find(b"stream")] if b"stream" in body else b""
        if re.search(rb"/Type\s*/ObjStm\b", head):
            packed = _decode_stream_object(body)
            budget -= len(packed)
            if budget < 0:
                raise ValueError("PDF object streams exceed the safe decompressed byte limit")
            streams.append(packed)
            objs.update(_unpack_object_stream(head, packed))
    return objs, streams


def _unpack_object_stream(head: bytes, packed: bytes) -> dict[int, bytes]:
    count = re.search(rb"/N\s+(\d+)", head)
    first = re.search(rb"/First\s+(\d+)", head)
    if not count or not first:
        return {}
    base = int(first.group(1))
    numbers = [int(x) for x in re.findall(rb"\d+", packed[:base])][: 2 * int(count.group(1))]
    pairs = list(zip(numbers[::2], numbers[1::2], strict=False))
    ends = [offset for _, offset in pairs[1:]] + [len(packed) - base]
    return {
        num: b" " + packed[base + offset : base + end] + b" "
        for (num, offset), end in zip(pairs, ends, strict=True)
    }


def _inflate(data: bytes) -> bytes:
    out = zlib.decompressobj().decompress(data, MAX_STREAM_DECOMPRESSED_BYTES + 1)
    if len(out) > MAX_STREAM_DECOMPRESSED_BYTES:
        raise ValueError("PDF stream exceeds safe decompressed byte limit")
    return out


def _ascii85(data: bytes) -> bytes:
    data = re.sub(rb"\s+", b"", data).removeprefix(b"<~")
    return base64.a85decode(data.split(b"~>")[0])


def _ascii_hex(data: bytes) -> bytes:
    digits = re.sub(rb"\s+", b"", data.split(b">")[0])
    return bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode("ascii"))


_FILTERS = {
    b"FlateDecode": _inflate,
    b"ASCII85Decode": _ascii85,
    b"ASCIIHexDecode": _ascii_hex,
}


def _decode_stream_object(body: bytes) -> bytes:
    """A stream's decoded bytes; b"" when it is damaged or uses a filter this parser lacks."""
    sm = re.search(rb"stream\r?\n(.*?)(?:\r\n|\n|\r)?endstream", body, flags=re.DOTALL)
    if not sm:
        return b""
    data = sm.group(1)
    header = body[: sm.start()]
    if len(data) > MAX_STREAM_DECOMPRESSED_BYTES:
        raise ValueError("PDF stream exceeds safe byte limit")
    named = re.search(rb"/Filter\s*(?:\[(.*?)\]|/(\w+))", header, flags=re.DOTALL)
    names = [named.group(2)] if named and named.group(2) else []
    if named and named.group(1):
        names = re.findall(rb"/(\w+)", named.group(1))
    if (
        (b"/Filter" in header and not named)
        or any(name not in _FILTERS for name in names)
        or re.search(rb"/Predictor\s+(?:[2-9]|1\d)", header)
    ):
        return b""
    try:
        for name in names:
            data = _FILTERS[name](data)
    except (zlib.error, binascii.Error):
        return b""
    return data


def _page_box(body: bytes) -> list[float] | None:
    number = rb"([-+]?(?:\d+\.?\d*|\.\d+))"
    box = re.search(rb"/MediaBox\s*\[\s*" + rb"\s+".join([number] * 4) + rb"\s*\]", body)
    return [float(box.group(i)) for i in range(1, 5)] if box else None


def _page_turn(body: bytes) -> int | None:
    turn = re.search(rb"/Rotate\s+(-?\d+)", body)
    return int(turn.group(1)) % 360 if turn else None


def _pages_in_order(objs: dict[int, bytes]) -> list[tuple[int, list[float], int]]:
    """Each page's object number, page box and rotation in document order.

    The box and the rotation come down the /Pages tree when a page doesn't set its own."""
    kids_of: dict[int, list[int]] = {}
    loose: list[int] = []
    root: int | None = None
    for num, body in objs.items():
        if re.search(rb"/Type\s*/Catalog\b", body):
            m = re.search(rb"/Pages\s+(\d+)\s+\d+\s+R", body)
            if m:
                root = int(m.group(1))
        if re.search(rb"/Type\s*/Pages\b", body):
            km = re.search(rb"/Kids\s*\[(.*?)\]", body, flags=re.DOTALL)
            kids_of[num] = (
                [int(x) for x in re.findall(rb"(\d+)\s+\d+\s+R", km.group(1))] if km else []
            )
        elif re.search(rb"/Type\s*/Page\b", body):
            loose.append(num)

    pages: list[tuple[int, list[float], int]] = []
    seen: set[int] = set()
    todo = [(root, A4_PT, 0)] if root in kids_of else []
    while todo:
        num, box, turn = todo.pop()
        if num in seen or num not in objs:
            continue
        seen.add(num)
        own_turn = _page_turn(objs[num])
        box, turn = _page_box(objs[num]) or box, turn if own_turn is None else own_turn
        if num in kids_of:
            todo += [(kid, box, turn) for kid in reversed(kids_of[num])]
        else:
            pages.append((num, box, turn))
    return pages or [
        (num, _page_box(objs[num]) or A4_PT, _page_turn(objs[num]) or 0) for num in sorted(loose)
    ]


def _page_text(obj_num: int, objs: dict[int, bytes]) -> str:
    body = objs.get(obj_num, b"")
    listed = re.search(rb"/Contents\s*\[(.*?)\]", body, flags=re.DOTALL)
    one = re.search(rb"/Contents\s+(\d+\s+\d+\s+R)", body)
    refs = listed.group(1) if listed else one.group(1) if one else b""
    texts: list[str] = []
    for ref in re.findall(rb"(\d+)\s+\d+\s+R", refs):
        try:
            texts.append(_extract_text_from_stream(_decode_stream_object(objs.get(int(ref), b""))))
        except ValueError:  # too large to read safely; the page still counts
            continue
    return " ".join(t for t in texts if t).strip()


def _clean_subprocess_env() -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "NO_PROXY": "*",
    }
    if os.environ.get("TMPDIR"):
        env["TMPDIR"] = os.environ["TMPDIR"]
    return env


def _run_tool(cmd: list[str], *, timeout_s: float) -> str | None:
    """A local tool's output, None when it is missing, fails or takes too long."""
    tool = shutil.which(cmd[0])
    if not tool or timeout_s <= 0:
        return None
    with tempfile.TemporaryFile() as out:  # on disk, so a hostile file can't fill the memory
        try:
            proc = subprocess.run(
                [tool, *cmd[1:]],
                stdout=out,
                stderr=subprocess.DEVNULL,
                timeout=timeout_s,
                env=_clean_subprocess_env(),
            )
        except subprocess.TimeoutExpired:
            return None
        if proc.returncode != 0:
            return None
        out.seek(0)
        return out.read(MAX_TOOL_OUTPUT_BYTES).decode("utf-8", errors="replace")


def _poppler_pages(
    pdf_path: Path, *, max_pages: int, timeout_s: float
) -> list[tuple[list[float], int]] | None:
    """Each page's box and rotation from `pdfinfo`; None when it isn't there or can't tell."""
    out = _run_tool(
        ["pdfinfo", "-box", "-f", "1", "-l", str(max_pages + 1), str(pdf_path)],
        timeout_s=timeout_s,
    )
    if out is None:
        return None
    turns = {int(n): int(t) for n, t in re.findall(r"^Page\s+(\d+) rot:\s+(-?\d+)", out, re.M)}
    boxes = {
        int(n): [float(v) for v in box.split()]
        for n, box in re.findall(r"^Page\s+(\d+) MediaBox:((?:\s+-?[\d.]+){4})\s*$", out, re.M)
    }
    pages = [(boxes[n], turns.get(n, 0) % 360) for n in sorted(boxes)]
    return pages if sorted(boxes) == list(range(1, len(boxes) + 1)) and pages else None


def _poppler_texts(pdf_path: Path, *, pages: int, timeout_s: float) -> list[str] | None:
    """Each page's text from `pdftotext`, which knows the fonts' encodings."""
    out = _run_tool(
        ["pdftotext", "-q", "-enc", "UTF-8", "-f", "1", "-l", str(pages), str(pdf_path), "-"],
        timeout_s=timeout_s,
    )
    if out is None:
        return None
    texts = [re.sub(r"\s+", " ", t).strip()[:MAX_PAGE_TEXT_CHARS] for t in out.split("\f")]
    return (texts + [""] * pages)[:pages]


def _render_page_png(
    pdf_path: Path,
    page: dict[str, Any],
    out_png: Path,
    *,
    dpi: int,
    max_pixels: int,
    timeout_s: float,
    rotation_deg: int = 0,
    crop_norm: list[float] | None = None,
) -> dict[str, Any]:
    """One page, or the part of it `crop_norm` names, as a PNG of at most `max_pixels`.

    The resolution comes down for a page too large to fit, before anything is drawn."""

    def failed(reason: str) -> dict[str, Any]:
        return {"rendered": False, "renderer_version": "pdftoppm", "reason": reason}

    pdftoppm = shutil.which("pdftoppm")
    if not pdftoppm:
        return {"rendered": False, "renderer_version": "none", "reason": "pdftoppm_not_installed"}
    if timeout_s <= 0:
        return failed("render_timeout")

    x0, y0, x1, y1 = crop_norm or (0.0, 0.0, 1.0, 1.0)
    shown = (page["width_pt"], page["height_pt"])
    if page["rotation_deg"] in (90, 270):
        shown = shown[::-1]
    area_in2 = shown[0] * (x1 - x0) / 72 * shown[1] * (y1 - y0) / 72
    if area_in2 <= 0:
        return failed("empty_page")
    dpi = min(dpi, int((max_pixels / area_in2) ** 0.5))
    if dpi < 1:
        return failed("page_too_large")
    # Raw pixels, compressed below: pdftoppm's own PNGs take ten times as long to write.
    cmd = [pdftoppm, "-r", str(dpi), "-f", str(page["page_number"])]
    cmd += ["-l", str(page["page_number"]), "-singlefile"]
    if crop_norm is not None:
        wide, high = (max(1, math.ceil(side * dpi / 72)) for side in shown)
        left, top = min(wide - 1, round(x0 * wide)), min(high - 1, round(y0 * high))
        cmd += ["-x", str(left), "-y", str(top)]
        cmd += ["-W", str(max(1, round(x1 * wide) - left))]
        cmd += ["-H", str(max(1, round(y1 * high) - top))]

    from PIL import Image

    Image.MAX_IMAGE_PIXELS = max_pixels * 2
    out_png.parent.mkdir(parents=True, exist_ok=True)
    pixels = out_png.with_suffix(".ppm")
    try:
        proc = subprocess.run(
            [*cmd, str(pdf_path), str(out_png.with_suffix(""))],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout_s,
            env=_clean_subprocess_env(),
        )
        if proc.returncode != 0 or not pixels.is_file():
            return failed("pdftoppm_failed")
        with Image.open(pixels) as img:
            if rotation_deg % 360:
                # PIL rotates counter-clockwise; negate for clockwise architectural rotation.
                img = img.rotate(-(rotation_deg % 360), expand=True)
            w, h = img.size
            img.save(out_png, "PNG")
    except subprocess.TimeoutExpired:
        return failed("render_timeout")
    except (OSError, ValueError, Image.DecompressionBombError):
        out_png.unlink(missing_ok=True)
        return failed("unreadable_render")
    finally:
        pixels.unlink(missing_ok=True)
    return {
        "rendered": True,
        "renderer_version": f"pdftoppm@dpi{dpi}",
        "width_px": w,
        "height_px": h,
        "path": str(out_png),
    }


def _ocr_png_local_danish(png_path: Path, *, timeout_s: float) -> str | None:
    text = _run_tool(["tesseract", str(png_path), "stdout", "-l", "dan"], timeout_s=timeout_s)
    return re.sub(r"\s+", " ", text).strip()[:MAX_PAGE_TEXT_CHARS] if text else None


def inspect_pdf_file(
    pdf_path: Path,
    *,
    max_bytes: int = 250_000_000,
    max_pages: int = 250,
    preview_dir: Path | None = None,
    render_pages: list[int] | None = None,
    dpi: int = 120,
    max_pixels: int = 16_000_000,
    allow_ocr: bool = False,
    render_timeout_s: int = 20,
    crop_norm: list[float] | None = None,
    extra_rotation_deg: int = 0,
    single_output_png: Path | None = None,
    read_text: bool = True,
    time_limit_s: float | None = None,
) -> dict[str, Any]:
    """Check one PDF and describe its pages; `render_pages` are drawn as PNGs too.

    Poppler's tools read the pages when they are installed, this file's own parser otherwise.
    Everything started here ends within `time_limit_s`; what there was no time for says so."""
    deadline = time.monotonic() + time_limit_s if time_limit_s else math.inf

    def time_for(limit: float) -> float:
        return min(limit, deadline - time.monotonic())

    if not pdf_path.is_file():
        return {"valid": False, "error_code": "missing_file", "error": "PDF file not found"}
    size = pdf_path.stat().st_size
    if size <= 0:
        return {"valid": False, "error_code": "empty_file", "error": "PDF file is empty"}
    if size > max_bytes:
        return {
            "valid": False,
            "error_code": "file_too_large",
            "error": f"PDF exceeds maximum allowed size of {max_bytes} bytes",
        }
    raw = pdf_path.read_bytes()
    head_lower = raw[:512].lstrip().lower()
    if any(marker in head_lower for marker in HTML_MARKERS):
        return {
            "valid": False,
            "error_code": "html_response",
            "error": "Rejected HTML page (likely portal login or error page) instead of PDF",
        }
    if not raw.startswith(b"%PDF-"):
        return {
            "valid": False,
            "error_code": "invalid_signature",
            "error": "File does not begin with a valid %PDF- header",
        }
    if b"%%EOF" not in raw[-4096:] and b"%%EOF" not in raw:
        return {
            "valid": False,
            "error_code": "broken_pdf",
            "error": "PDF appears truncated (missing %%EOF trailer)",
        }

    tools = {
        "renderer_available": bool(shutil.which("pdftoppm")),
        "ocr_available": bool(shutil.which("tesseract")),
    }
    encrypted = bool(re.search(rb"/Encrypt\b", raw))
    objs, streams = ({}, []) if encrypted else _parse_pdf_objects(raw)
    warnings: list[str] = []
    for marker, code in ACTIVE_CONTENT_MARKERS.items():
        if code not in warnings and any(marker in part for part in (raw, *streams)):
            warnings.append(code)

    if encrypted:
        return {
            "valid": True,
            "encrypted": True,
            "byte_count": size,
            "page_count": 0,
            "pages": [],
            "security_warnings": warnings,
            **tools,
        }

    own_pages = _pages_in_order(objs)
    found = _poppler_pages(pdf_path, max_pages=max_pages, timeout_s=time_for(10))
    found = found or [(box, turn) for _, box, turn in own_pages]
    if not found:
        return {
            "valid": False,
            "error_code": "broken_pdf",
            "error": "PDF contains no readable page objects",
        }
    if len(found) > max_pages:
        return {
            "valid": False,
            "error_code": "page_limit_exceeded",
            "error": f"PDF has more than {max_pages} pages, the limit",
        }

    texts = [""] * len(found)
    if read_text:
        limit = 0.7 * time_for(math.inf)  # leaves this file's parser some
        texts = _poppler_texts(pdf_path, pages=len(found), timeout_s=limit) or texts
        if len(own_pages) == len(found):
            for i, (obj_num, _, _) in enumerate(own_pages):
                if not texts[i] and time_for(1) > 0:
                    texts[i] = _page_text(obj_num, objs)
    text_complete = time_for(1) > 0
    pages: list[dict[str, Any]] = [
        {
            "page_number": number,
            "rotation_deg": turn,
            "mediabox_pt": box,
            "width_pt": abs(box[2] - box[0]),
            "height_pt": abs(box[3] - box[1]),
            "text": text,
            "untrusted_evidence": True,
            "ocr_used": False,
            "preview": None,
        }
        for number, ((box, turn), text) in enumerate(zip(found, texts, strict=True), start=1)
    ]

    def draw(page: dict[str, Any]) -> None:
        out_png = single_output_png or preview_dir / f"page-{page['page_number']:04d}.png"
        page["preview"] = _render_page_png(
            pdf_path,
            page,
            out_png,
            dpi=dpi,
            max_pixels=max_pixels,
            timeout_s=time_for(render_timeout_s),
            rotation_deg=extra_rotation_deg,
            crop_norm=crop_norm,
        )
        if allow_ocr and not page["text"] and page["preview"]["rendered"]:
            text = _ocr_png_local_danish(out_png, timeout_s=time_for(render_timeout_s))
            if text:
                page["text"] = text
                page["ocr_used"] = True

    if preview_dir is not None or single_output_png is not None:
        wanted = set(render_pages or ())
        with ThreadPoolExecutor(RENDER_WORKERS) as pool:
            list(pool.map(draw, [p for p in pages if p["page_number"] in wanted]))

    return {
        "valid": True,
        "encrypted": False,
        "byte_count": size,
        "page_count": len(pages),
        "pages": pages,
        "text_complete": text_complete,
        "security_warnings": warnings,
        **tools,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Constrained PDF inspection worker")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--max-bytes", type=int, default=250_000_000)
    parser.add_argument("--max-pages", type=int, default=250)
    parser.add_argument("--preview-dir", type=Path)
    parser.add_argument("--single-output-png", type=Path)
    parser.add_argument("--render-pages", default="")
    parser.add_argument("--dpi", type=int, default=120)
    parser.add_argument("--max-pixels", type=int, default=16_000_000)
    parser.add_argument("--allow-ocr", action="store_true")
    parser.add_argument("--render-timeout-s", type=int, default=20)
    parser.add_argument("--crop", default="")
    parser.add_argument("--rotation-deg", type=int, default=0)
    parser.add_argument("--no-text", action="store_true")
    parser.add_argument("--time-limit-s", type=float)
    args = parser.parse_args(argv)

    render_pages = (
        [int(x) for x in args.render_pages.split(",") if x.strip()] if args.render_pages else []
    )
    crop_norm = [float(x) for x in args.crop.split(",")] if args.crop else None
    try:
        result = inspect_pdf_file(
            args.pdf,
            max_bytes=args.max_bytes,
            max_pages=args.max_pages,
            preview_dir=args.preview_dir,
            render_pages=render_pages,
            dpi=args.dpi,
            max_pixels=args.max_pixels,
            allow_ocr=args.allow_ocr,
            render_timeout_s=args.render_timeout_s,
            crop_norm=crop_norm,
            extra_rotation_deg=args.rotation_deg,
            single_output_png=args.single_output_png,
            read_text=not args.no_text,
            time_limit_s=args.time_limit_s,
        )
    except Exception as exc:
        result = {"valid": False, "error_code": "worker_error", "error": str(exc)}
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    disable_network()
    raise SystemExit(main())
