"""Turn an input file into a 300-dpi PNG page.

A PDF is rasterised with ImageMagick, or with Ghostscript when ImageMagick is
absent, or (macOS only, optional) with Quartz through pyobjc. A photographed
page is passed through: it is not re-rendered, only auto-oriented and checked
for enough pixels to OCR.

Nothing here touches the network.
"""
from __future__ import annotations

import shutil
import struct
import subprocess
from dataclasses import dataclass
from pathlib import Path

TARGET_DPI = 300
# A Letter page at 200 dpi is 1700 px wide. Below this, a page cannot carry
# 10-pt text: a 72-dpi render is 612 px. Camera photos are far above it.
MIN_RASTER_WIDTH = 1200
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}

MAGICK_NAMES = ("magick", "convert")
GS_NAMES = ("gs", "gswin64c", "gswin32c")


class RenderError(RuntimeError):
    """The input could not be turned into a page image."""


@dataclass(frozen=True)
class Rendered:
    path: Path
    dpi: int
    renderer: str
    width: int
    height: int
    source_width: int
    source_dpi: int | None
    upscaled: bool
    warnings: tuple[str, ...]


def which(names: tuple[str, ...]) -> str | None:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def _run(command: list[str]) -> subprocess.CompletedProcess:
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise RenderError(
            f"{Path(command[0]).name} failed ({result.returncode}): "
            f"{result.stderr.strip()[-800:]}"
        )
    return result


def _png_info(path: Path) -> tuple[int, int, int | None]:
    """Read width, height and declared dpi from a PNG header with no dependency."""
    data = path.read_bytes()[:65536]
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise RenderError(f"{path.name} is not a PNG")
    width = height = None
    dpi = None
    offset = 8
    while offset + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[offset:offset + 8])
        body = data[offset + 8:offset + 8 + length]
        if kind == b"IHDR" and len(body) >= 8:
            width, height = struct.unpack(">II", body[:8])
        elif kind == b"pHYs" and len(body) >= 9:
            ppu_x, ppu_y, unit = struct.unpack(">IIB", body[:9])
            if unit == 1:  # metres
                dpi = int(round(ppu_x * 0.0254))
        offset += 12 + length
        if kind == b"IDAT":
            break
    if not width or not height:
        raise RenderError(f"{path.name} has no readable IHDR")
    return width, height, dpi


def _image_info(path: Path) -> tuple[int, int, int | None]:
    if path.suffix.lower() == ".png":
        return _png_info(path)
    magick = which(MAGICK_NAMES)
    if not magick:
        raise RenderError(
            f"cannot read {path.suffix} without ImageMagick; convert it to PNG"
        )
    out = _run([magick, "identify", "-format", "%w %h %x %y %U", str(path)]).stdout
    parts = out.split()
    width, height = int(parts[0]), int(parts[1])
    dpi = None
    try:
        value = float(parts[2])
        unit = parts[4] if len(parts) > 4 else "PixelsPerInch"
        if unit.startswith("PixelsPerCentimeter"):
            value *= 2.54
        if value > 0:
            dpi = int(round(value))
    except (IndexError, ValueError):
        dpi = None
    return width, height, dpi


def _pdf_magick(pdf: Path, out: Path, dpi: int, page: int) -> bool:
    magick = which(MAGICK_NAMES)
    if not magick:
        return False
    _run([
        magick, "-density", str(dpi), f"{pdf}[{page}]",
        "-background", "white", "-alpha", "remove", "-alpha", "off",
        "-units", "PixelsPerInch", "-density", str(dpi), str(out),
    ])
    return out.exists()


def _pdf_ghostscript(pdf: Path, out: Path, dpi: int, page: int) -> bool:
    gs = which(GS_NAMES)
    if not gs:
        return False
    _run([
        gs, "-q", "-dNOPAUSE", "-dBATCH", "-dSAFER",
        "-sDEVICE=png16m", f"-r{dpi}",
        f"-dFirstPage={page + 1}", f"-dLastPage={page + 1}",
        f"-sOutputFile={out}", str(pdf),
    ])
    return out.exists()


def _pdf_quartz(pdf: Path, out: Path, dpi: int, page: int) -> bool:
    """Optional macOS fallback. Not exercised by the test suite; see README."""
    try:
        import Quartz  # type: ignore[import-not-found]
        from Foundation import NSURL  # type: ignore[import-not-found]
    except Exception:
        return False
    try:
        url = NSURL.fileURLWithPath_(str(pdf))
        document = Quartz.CGPDFDocumentCreateWithURL(url)
        page_ref = Quartz.CGPDFDocumentGetPage(document, page + 1)
        if page_ref is None:
            return False
        rect = Quartz.CGPDFPageGetBoxRect(page_ref, Quartz.kCGPDFMediaBox)
        scale = dpi / 72.0
        width = int(rect.size.width * scale)
        height = int(rect.size.height * scale)
        colour = Quartz.CGColorSpaceCreateDeviceRGB()
        context = Quartz.CGBitmapContextCreate(
            None, width, height, 8, 0, colour, Quartz.kCGImageAlphaPremultipliedFirst
        )
        Quartz.CGContextSetRGBFillColor(context, 1, 1, 1, 1)
        Quartz.CGContextFillRect(context, Quartz.CGRectMake(0, 0, width, height))
        Quartz.CGContextScaleCTM(context, scale, scale)
        Quartz.CGContextDrawPDFPage(context, page_ref)
        image = Quartz.CGBitmapContextCreateImage(context)
        dest = Quartz.CGImageDestinationCreateWithURL(
            NSURL.fileURLWithPath_(str(out)), "public.png", 1, None
        )
        Quartz.CGImageDestinationAddImage(dest, image, None)
        Quartz.CGImageDestinationFinalize(dest)
        return out.exists()
    except Exception:
        return False


def page_count(path: Path) -> int:
    """How many pages an input has. Photos are one page; PDFs ask the renderer."""
    if path.suffix.lower() != ".pdf":
        return 1
    gs = next((shutil.which(name) for name in GS_NAMES if shutil.which(name)), None)
    if gs:
        quoted = str(path).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        try:
            completed = subprocess.run(
                [gs, "-q", "-dNODISPLAY", "-dSAFER", "-c",
                 f"({quoted}) (r) file runpdfbegin pdfpagecount = quit"],
                capture_output=True, text=True, timeout=60,
            )
            lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
            if completed.returncode == 0 and lines and lines[-1].isdigit():
                return max(1, int(lines[-1]))
        except (OSError, subprocess.SubprocessError):
            pass
    magick = next((shutil.which(name) for name in MAGICK_NAMES if shutil.which(name)), None)
    if magick:
        try:
            completed = subprocess.run(
                [magick, "identify", "-format", "%n\n", str(path)],
                capture_output=True, text=True, timeout=60,
            )
            pages = [int(x) for x in completed.stdout.split() if x.isdigit()]
            if completed.returncode == 0 and pages:
                return max(1, max(pages))
        except (OSError, subprocess.SubprocessError):
            pass
    return 1


def render(
    source: Path,
    workdir: Path,
    dpi: int = TARGET_DPI,
    page: int = 0,
) -> Rendered:
    """Return a 300-dpi PNG for one page of a PDF or for a photographed page."""
    if not source.exists():
        raise RenderError(f"no such file: {source.name}")
    workdir.mkdir(parents=True, exist_ok=True)
    suffix = source.suffix.lower()

    if suffix == ".pdf":
        out = workdir / f"{source.stem}-p{page}.png"
        attempts = (
            ("pdf-magick", _pdf_magick),
            ("pdf-ghostscript", _pdf_ghostscript),
            ("pdf-quartz", _pdf_quartz),
        )
        for name, renderer in attempts:
            try:
                if renderer(source, out, dpi, page):
                    width, height, declared = _png_info(out)
                    return Rendered(out, dpi, name, width, height, width, declared, False, ())
            except RenderError:
                continue
        raise RenderError(
            f"no PDF renderer available for {source.name}; install ImageMagick "
            "or Ghostscript (see README)"
        )

    if suffix not in IMAGE_SUFFIXES:
        raise RenderError(
            f"{source.name}: unsupported input type {suffix or '(none)'}; "
            "expected PDF or " + ", ".join(sorted(IMAGE_SUFFIXES))
        )

    width, height, source_dpi = _image_info(source)
    warnings: list[str] = []
    low = width < MIN_RASTER_WIDTH or (source_dpi is not None and source_dpi < 200)
    if not low:
        return Rendered(source, source_dpi or dpi, "photo-passthrough",
                        width, height, width, source_dpi, False, ())

    magick = which(MAGICK_NAMES)
    if not magick:
        raise RenderError(
            f"{source.name} is too low-resolution to OCR ({width}px wide) and "
            "ImageMagick is not installed to upscale it"
        )
    out = workdir / f"{source.stem}-upscaled.png"
    percent = max(100, int(round(dpi * 8.5 / width * 100)))
    _run([
        magick, str(source), "-auto-orient",
        "-filter", "Lanczos", "-resize", f"{percent}%",
        "-units", "PixelsPerInch", "-density", str(dpi), str(out),
    ])
    new_width, new_height, _ = _png_info(out)
    warnings.append(
        f"low-resolution input ({width}px wide, {source_dpi or 'unknown'} dpi); "
        f"upscaled to {new_width}px, not recovered detail"
    )
    return Rendered(out, dpi, "upscaled", new_width, new_height, width, source_dpi,
                    True, tuple(warnings))
