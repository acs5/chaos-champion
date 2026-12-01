"""Screen capture and text recognition (Windows built-in OCR)."""

from __future__ import annotations

import asyncio

import mss
from PIL import Image, ImageChops, ImageOps

from winrt.windows.globalization import Language
from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
from winrt.windows.media.ocr import OcrEngine
from winrt.windows.storage.streams import DataWriter


class Capturer:
    """Grabs a screen region. mss handles are per-thread, so make one per thread."""

    def __init__(self):
        self._sct = getattr(mss, "MSS", None)() if hasattr(mss, "MSS") else mss.mss()

    def grab(self, region: tuple[int, int, int, int]) -> Image.Image:
        left, top, width, height = region
        shot = self._sct.grab({"left": left, "top": top, "width": width, "height": height})
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")

    def grab_monitor_at(self, x: int, y: int) -> tuple[Image.Image, tuple[int, int]]:
        """The monitor containing point (x, y), plus its top-left origin."""
        mon = next(
            (m for m in self._sct.monitors[1:]
             if m["left"] <= x < m["left"] + m["width"] and m["top"] <= y < m["top"] + m["height"]),
            self._sct.monitors[1],
        )
        shot = self._sct.grab(mon)
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        return img, (mon["left"], mon["top"])

    def close(self):
        self._sct.close()


_TEXT_LO, _TEXT_HI = 90, 150
_TEXT_RAMP = [0 if v <= _TEXT_LO else 255 if v >= _TEXT_HI else (v - _TEXT_LO) * 255 // (_TEXT_HI - _TEXT_LO)
              for v in range(256)]


def preprocess(img: Image.Image, scale: float = 2.0) -> Image.Image:
    """Make PoE tooltip text OCR-friendly: dark text on a white background.

    Mod text is coloured (blue/white/gold) on a dark see-through panel, so
    the brightest channel of each pixel separates text from background. Text
    is 160-255 bright; whatever shows through the panel (inventory digits,
    the game world) stays under ~90. Cutting there - rather than stretching
    contrast, which made those background digits readable - stops them
    leaking into mod lines ("20%" read as "1000/0").
    """
    r, g, b = img.split()
    gray = ImageChops.lighter(ImageChops.lighter(r, g), b)
    gray = gray.point(_TEXT_RAMP)
    gray = ImageOps.invert(gray)
    if scale != 1.0:
        gray = gray.resize((int(gray.width * scale), int(gray.height * scale)), Image.LANCZOS)
    return gray


def auto_scale(region_width: int) -> float:
    """Upscale small captures (low resolution / small UI) so text is ~readable;
    leave large ones alone, since OCR time grows with pixel count."""
    return max(1.0, min(2.0, 1200 / max(1, region_width)))


def masks_differ(a: Image.Image | None, b: Image.Image | None, min_fraction: float = 0.002) -> bool:
    """Did the tooltip text change? Compares two :func:`text_mask` results.

    Text is sparse, so this counts changed pixels rather than averaging -
    one changed mod line is enough.
    """
    if a is None or b is None or a.size != b.size:
        return True
    changed = ImageChops.difference(a, b).histogram()[255]
    return changed > min_fraction * a.width * a.height


def text_mask(img: Image.Image) -> Image.Image:
    """Half-res mask of bright (text) pixels. The game seen through the dark
    tooltip panel stays below the threshold, so it doesn't count as a change."""
    small = img.resize((max(1, img.width // 2), max(1, img.height // 2)), Image.NEAREST)
    r, g, b = small.split()
    bright = ImageChops.lighter(ImageChops.lighter(r, g), b)
    return bright.point(lambda v: 255 if v >= 120 else 0)


class WindowsOcr:
    """Thin synchronous wrapper around Windows.Media.Ocr.

    Not thread-safe: create and use it from a single thread.
    """

    def __init__(self, language: str | None = None):
        if language:
            self._engine = OcrEngine.try_create_from_language(Language(language))
        else:
            self._engine = OcrEngine.try_create_from_user_profile_languages()
            if self._engine is None:
                self._engine = OcrEngine.try_create_from_language(Language("en-US"))
        if self._engine is None:
            raise RuntimeError(
                "Windows OCR is not available. Install an OCR language pack: "
                "Settings > Time & language > Language & region > add English (United States)."
            )
        self._loop = asyncio.new_event_loop()

    def recognize(self, img: Image.Image) -> list[str]:
        return [text for text, _box in self.recognize_lines(img)]

    def recognize_lines(self, img: Image.Image) -> list[tuple[str, tuple[float, float, float, float]]]:
        """[(line text, (x, y, w, h) in img pixels)]"""
        rgba = img.convert("RGBA")
        shrink = 1.0
        max_dim = OcrEngine.max_image_dimension
        if rgba.width > max_dim or rgba.height > max_dim:
            shrink = max(rgba.width, rgba.height) / max_dim
            rgba.thumbnail((max_dim, max_dim))
        writer = DataWriter()
        writer.write_bytes(rgba.tobytes())
        bitmap = SoftwareBitmap.create_copy_from_buffer(
            writer.detach_buffer(), BitmapPixelFormat.RGBA8, rgba.width, rgba.height
        )
        result = self._loop.run_until_complete(self._recognize(bitmap))
        out = []
        for line in result.lines:
            rects = [w.bounding_rect for w in line.words]
            if rects:
                x0 = min(r.x for r in rects)
                y0 = min(r.y for r in rects)
                x1 = max(r.x + r.width for r in rects)
                y1 = max(r.y + r.height for r in rects)
                box = (x0 * shrink, y0 * shrink, (x1 - x0) * shrink, (y1 - y0) * shrink)
            else:
                box = (0.0, 0.0, 0.0, 0.0)
            out.append((line.text, box))
        return out

    async def _recognize(self, bitmap):
        return await self._engine.recognize_async(bitmap)

    def close(self):
        self._loop.close()


def _gold_mask(img: Image.Image) -> Image.Image:
    r, g, b = img.split()
    return ImageChops.multiply(
        ImageChops.multiply(r.point(lambda v: 255 if v >= 150 else 0),
                            g.point(lambda v: 255 if 95 <= v <= 210 else 0)),
        b.point(lambda v: 255 if v <= 125 else 0),
    )


def find_separators(img: Image.Image) -> list[int]:
    """y positions of the thin gold lines PoE draws between tooltip sections.

    A separator is a short run of rows with a long *unbroken* stretch of
    bright gold; gold text has gold pixels too, but never 110px in a row.
    """
    mask = _gold_mask(img)
    w, h = mask.size
    # Cheap first pass: rows with plenty of gold at all.
    per_row = mask.resize((1, h), Image.BOX).tobytes()
    candidates = [y for y, v in enumerate(per_row) if v * w / 255 >= 100]
    rows = []
    for y in candidates:
        line = mask.crop((0, y, w, y + 1)).tobytes()
        best = run = 0
        for v in line:
            run = run + 1 if v else 0
            best = max(best, run)
        if 110 <= best <= w * 0.6:  # long, but not a full-width UI border
            rows.append(y)
    seps = []
    for y in rows:  # merge neighbouring rows into one separator
        if seps and y - seps[-1][-1] <= 3:
            seps[-1].append(y)
        else:
            seps.append([y])
    return [sum(s) // len(s) for s in seps if len(s) <= 8]
