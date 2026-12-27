"""Constrained, secret-free, network-disabled PDF parser & bounded preview worker subprocess."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import zlib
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
MAX_PAGE_TEXT_CHARS = 50_000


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


def _extract_text_from_stream(stream_bytes: bytes) -> str:
    """Extract literal and hex text operators (Tj, TJ, ', \") from one PDF content stream."""
    chunks: list[str] = []
    # Match (text) Tj or [(a) -20 (b)] TJ or <hex> Tj
    i = 0
    n = len(stream_bytes)
    while i < n:
        b = stream_bytes[i]
        if b == ord("("):
            depth = 1
            j = i + 1
            escaped = False
            while j < n and depth > 0:
                c = stream_bytes[j]
                if escaped:
                    escaped = False
                elif c == 92:
                    escaped = True
                elif c == ord("("):
                    depth += 1
                elif c == ord(")"):
                    depth -= 1
                j += 1
            literal = stream_bytes[i + 1 : j - 1]
            # Confirm followed soon by Tj / ' / " / ] TJ
            lookahead = stream_bytes[j : min(n, j + 160)]
            if re.search(rb"\b(Tj|TJ)\b|['\"]", lookahead):
                decoded = _decode_pdf_literal(literal)
                if decoded:
                    chunks.append(decoded)
            i = j
            continue
        if b == ord("<") and i + 1 < n and stream_bytes[i + 1] != ord("<"):
            j = stream_bytes.find(b">", i + 1)
            if j != -1:
                hex_part = re.sub(rb"\s+", b"", stream_bytes[i + 1 : j])
                lookahead = stream_bytes[j + 1 : min(n, j + 120)]
                if (
                    hex_part
                    and len(hex_part) <= 4096
                    and re.fullmatch(rb"[0-9A-Fa-f]+", hex_part)
                    and re.search(rb"\b(Tj|TJ)\b", lookahead)
                ):
                    if len(hex_part) % 2 == 1:
                        hex_part += b"0"
                    raw = bytes.fromhex(hex_part.decode("ascii"))
                    if raw.startswith(b"\xfe\xff"):
                        chunks.append(raw[2:].decode("utf-16-be", errors="replace"))
                    else:
                        chunks.append(raw.decode("latin-1", errors="replace"))
                i = j + 1
                continue
        i += 1
    text = " ".join(c.strip() for c in chunks if c.strip())
    return re.sub(r"\s+", " ", text)[:MAX_PAGE_TEXT_CHARS]


def _parse_pdf_objects(raw: bytes) -> dict[int, bytes]:
    """Parse numbered indirect PDF objects (N G obj ... endobj)."""
    objs: dict[int, bytes] = {}
    for match in re.finditer(rb"(\d+)\s+\d+\s+obj\b(.*?)\bendobj\b", raw, flags=re.DOTALL):
        obj_num = int(match.group(1))
        objs[obj_num] = match.group(2)
    return objs


def _decode_stream_object(body: bytes) -> bytes:
    sm = re.search(rb"stream\r?\n(.*?)\r?\nendstream", body, flags=re.DOTALL)
    if not sm:
        return b""
    data = sm.group(1)
    header = body[: sm.start()]
    if b"/FlateDecode" in header:
        decomp = zlib.decompressobj()
        out = decomp.decompress(data, MAX_STREAM_DECOMPRESSED_BYTES + 1)
        if len(out) > MAX_STREAM_DECOMPRESSED_BYTES:
            raise ValueError("PDF stream exceeds safe decompressed byte limit")
        return out
    if len(data) > MAX_STREAM_DECOMPRESSED_BYTES:
        raise ValueError("PDF stream exceeds safe byte limit")
    return data


def _extract_page_refs_in_order(objs: dict[int, bytes]) -> list[int]:
    """Resolve page object numbers in document order from the /Pages tree (fallback: /Type /Page)."""
    pages_nodes: dict[int, list[int]] = {}
    page_leaves: list[int] = []
    root_pages: int | None = None

    for num, body in objs.items():
        if re.search(rb"/Type\s*/Catalog\b", body):
            m = re.search(rb"/Pages\s+(\d+)\s+\d+\s+R", body)
            if m:
                root_pages = int(m.group(1))
        if re.search(rb"/Type\s*/Pages\b", body):
            km = re.search(rb"/Kids\s*\[(.*?)\]", body, flags=re.DOTALL)
            kids = [int(x) for x in re.findall(rb"(\d+)\s+\d+\s+R", km.group(1))] if km else []
            pages_nodes[num] = kids
        elif re.search(rb"/Type\s*/Page\b", body):
            page_leaves.append(num)

    ordered: list[int] = []
    visited: set[int] = set()

    def walk(node_id: int) -> None:
        if node_id in visited:
            return
        visited.add(node_id)
        if node_id in pages_nodes:
            for kid in pages_nodes[node_id]:
                walk(kid)
        elif node_id in objs:
            ordered.append(node_id)

    if root_pages is not None and root_pages in pages_nodes:
        walk(root_pages)
    if not ordered:
        ordered = sorted(page_leaves)
    return ordered


def _parse_page_info(page_num: int, obj_num: int, objs: dict[int, bytes]) -> dict[str, Any]:
    body = objs.get(obj_num, b"")
    rotate = 0
    rm = re.search(rb"/Rotate\s+(-?\d+)", body)
    if rm:
        rotate = int(rm.group(1)) % 360

    mediabox = [0.0, 0.0, 595.0, 842.0]
    mb = re.search(
        rb"/MediaBox\s*\[\s*([-+\d.]+)\s+([-+\d.]+)\s+([-+\d.]+)\s+([-+\d.]+)\s*\]",
        body,
    )
    if mb:
        mediabox = [float(mb.group(i)) for i in range(1, 5)]

    content_ids: list[int] = []
    cm_arr = re.search(rb"/Contents\s*\[(.*?)\]", body, flags=re.DOTALL)
    if cm_arr:
        content_ids = [int(x) for x in re.findall(rb"(\d+)\s+\d+\s+R", cm_arr.group(1))]
    else:
        cm_one = re.search(rb"/Contents\s+(\d+)\s+\d+\s+R", body)
        if cm_one:
            content_ids = [int(cm_one.group(1))]

    texts: list[str] = []
    for cid in content_ids:
        cbody = objs.get(cid, b"")
        stream = _decode_stream_object(cbody)
        if stream:
            extracted = _extract_text_from_stream(stream)
            if extracted:
                texts.append(extracted)
    page_text = " ".join(texts).strip()
    return {
        "page_number": page_num,
        "rotation_deg": rotate,
        "mediabox_pt": mediabox,
        "width_pt": abs(mediabox[2] - mediabox[0]),
        "height_pt": abs(mediabox[3] - mediabox[1]),
        "text": page_text,
        "untrusted_evidence": True,
    }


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


def _render_page_png(
    pdf_path: Path,
    page_number: int,
    out_png: Path,
    *,
    dpi: int,
    max_pixels: int,
    timeout_s: int,
    rotation_deg: int = 0,
    crop_norm: list[float] | None = None,
) -> dict[str, Any]:
    pdftoppm = shutil.which("pdftoppm")
    if not pdftoppm:
        return {"rendered": False, "renderer_version": "none", "reason": "pdftoppm_not_installed"}

    out_png.parent.mkdir(parents=True, exist_ok=True)
    prefix = out_png.with_suffix("")
    proc = subprocess.run(
        [
            pdftoppm,
            "-png",
            "-r",
            str(dpi),
            "-f",
            str(page_number),
            "-l",
            str(page_number),
            "-singlefile",
            str(pdf_path),
            str(prefix),
        ],
        capture_output=True,
        text=True,
        timeout=timeout_s,
        env=_clean_subprocess_env(),
    )
    if proc.returncode != 0 or not out_png.is_file():
        return {
            "rendered": False,
            "renderer_version": "pdftoppm",
            "reason": "pdftoppm_failed",
        }

    from PIL import Image

    Image.MAX_IMAGE_PIXELS = max_pixels * 2
    with Image.open(out_png) as img:
        img = img.convert("RGB")
        orig_w, orig_h = img.size
        if crop_norm is not None:
            x0, y0, x1, y1 = crop_norm
            box = (
                max(0, min(orig_w - 1, round(x0 * orig_w))),
                max(0, min(orig_h - 1, round(y0 * orig_h))),
                max(1, min(orig_w, round(x1 * orig_w))),
                max(1, min(orig_h, round(y1 * orig_h))),
            )
            if box[2] <= box[0] or box[3] <= box[1]:
                raise ValueError("Invalid crop rectangle")
            img = img.crop(box)
        if rotation_deg % 360:
            # PIL rotates counter-clockwise; negate for clockwise architectural rotation.
            img = img.rotate(-(rotation_deg % 360), expand=True)
        w, h = img.size
        if w * h > max_pixels:
            scale = (max_pixels / (w * h)) ** 0.5
            img = img.resize(
                (max(1, round(w * scale)), max(1, round(h * scale))),
                Image.Resampling.LANCZOS,
            )
            w, h = img.size
        img.save(out_png, "PNG", optimize=True)
    return {
        "rendered": True,
        "renderer_version": f"pdftoppm@dpi{dpi}",
        "width_px": w,
        "height_px": h,
        "path": str(out_png),
    }


def _ocr_png_local_danish(png_path: Path, *, timeout_s: int) -> str | None:
    tesseract = shutil.which("tesseract")
    if not tesseract or not png_path.is_file():
        return None
    proc = subprocess.run(
        [tesseract, str(png_path), "stdout", "-l", "dan"],
        capture_output=True,
        text=True,
        timeout=timeout_s,
        env=_clean_subprocess_env(),
    )
    if proc.returncode != 0:
        return None
    return re.sub(r"\s+", " ", proc.stdout).strip()[:MAX_PAGE_TEXT_CHARS]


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
) -> dict[str, Any]:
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

    warnings: list[str] = []
    for marker, code in ACTIVE_CONTENT_MARKERS.items():
        if marker in raw and code not in warnings:
            warnings.append(code)

    encrypted = bool(re.search(rb"/Encrypt\b", raw))
    if encrypted:
        return {
            "valid": True,
            "encrypted": True,
            "byte_count": size,
            "page_count": 0,
            "pages": [],
            "security_warnings": warnings,
            "renderer_available": bool(shutil.which("pdftoppm")),
            "ocr_available": bool(shutil.which("tesseract")),
        }

    objs = _parse_pdf_objects(raw)
    page_refs = _extract_page_refs_in_order(objs)
    if not page_refs:
        return {
            "valid": False,
            "error_code": "broken_pdf",
            "error": "PDF contains no readable page objects",
        }
    if len(page_refs) > max_pages:
        return {
            "valid": False,
            "error_code": "page_limit_exceeded",
            "error": f"PDF has {len(page_refs)} pages, exceeding limit of {max_pages}",
        }

    pages: list[dict[str, Any]] = []
    wanted_render = set(render_pages) if render_pages is not None else set()
    for idx, obj_num in enumerate(page_refs, start=1):
        pinfo = _parse_page_info(idx, obj_num, objs)
        pinfo["ocr_used"] = False
        pinfo["preview"] = None
        if idx in wanted_render and (preview_dir is not None or single_output_png is not None):
            out_png = (
                single_output_png
                if single_output_png is not None
                else preview_dir / f"page-{idx:04d}.png"
            )
            rendered = _render_page_png(
                pdf_path,
                idx,
                out_png,
                dpi=dpi,
                max_pixels=max_pixels,
                timeout_s=render_timeout_s,
                rotation_deg=extra_rotation_deg,
                crop_norm=crop_norm,
            )
            pinfo["preview"] = rendered
            if allow_ocr and not pinfo["text"] and rendered.get("rendered"):
                ocr_text = _ocr_png_local_danish(out_png, timeout_s=render_timeout_s)
                if ocr_text:
                    pinfo["text"] = ocr_text
                    pinfo["ocr_used"] = True
        pages.append(pinfo)

    return {
        "valid": True,
        "encrypted": False,
        "byte_count": size,
        "page_count": len(pages),
        "pages": pages,
        "security_warnings": warnings,
        "renderer_available": bool(shutil.which("pdftoppm")),
        "ocr_available": bool(shutil.which("tesseract")),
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
        )
    except Exception as exc:
        result = {"valid": False, "error_code": "worker_error", "error": str(exc)}
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    disable_network()
    raise SystemExit(main())
