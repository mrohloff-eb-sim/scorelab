"""Decode source pages to a bounded, EXIF-oriented coordinate system for the editor."""
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError
from fastapi import HTTPException
from scanner.layout import detect_staffs


MAX_BYTES = 24 * 1024 * 1024
MAX_PAGES = 20
MAX_PIXELS = 20_000_000


def _render(image):
    if image.width * image.height > MAX_PIXELS:
        raise ValueError("This page exceeds the 20-megapixel limit.")
    # White paper behind transparent PNG pixels keeps training crops consistent.
    rgba = image.convert("RGBA")
    paper = Image.new("RGB", rgba.size, "white")
    paper.paste(rgba, mask=rgba.getchannel("A"))
    paper.thumbnail((2600, 3400))
    regions = detect_staffs(paper)
    stream = BytesIO()
    paper.save(stream, format="PNG")
    return stream.getvalue(), paper.width, paper.height, regions


def decode(data, filename):
    name = Path((filename or "Page").replace("\\", "/")).name[:160]
    pages = []
    try:
        if data.startswith(b"%PDF-"):
            import pypdfium2 as pdfium
            with pdfium.PdfDocument(data) as document:
                if not 1 <= len(document) <= MAX_PAGES:
                    raise ValueError("Use a PDF containing 1–20 pages.")
                for index in range(len(document)):
                    page = document[index]
                    try:
                        width, height = page.get_size()
                        if min(width, height) <= 0:
                            raise ValueError("Invalid PDF page size.")
                        scale = min(2.0, 2200 / width, 3000 / height)
                        bitmap = page.render(scale=scale)
                        try:
                            pages.append((f"{name} · {index + 1}", *_render(bitmap.to_pil())))
                        finally:
                            bitmap.close()
                    finally:
                        page.close()
        else:
            with Image.open(BytesIO(data), formats=["PNG", "JPEG", "WEBP", "TIFF", "BMP"]) as source:
                if getattr(source, "n_frames", 1) != 1:
                    raise ValueError("Use single-page images or a multipage PDF.")
                if source.width * source.height > MAX_PIXELS:
                    raise ValueError("Use a page under 20 megapixels.")
                pages.append((name, *_render(ImageOps.exif_transpose(source))))
    except (ValueError, OSError, RuntimeError, Image.DecompressionBombError, UnidentifiedImageError) as exc:
        raise HTTPException(422, f"Could not read the page: {exc}") from exc
    return name, pages
