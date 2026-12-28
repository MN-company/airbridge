"""Read the text in a screenshot with the recogniser built into the system.

macOS: Vision. Windows 10/11: Windows.Media.Ocr. Both work offline. Elsewhere,
or when anything fails, `read_text` returns None and the caller sends the
image, so this module is only ever a shortcut: a page of text is about 1 KB,
its picture 50 KB or more, and Bluetooth is the slow part of the trip.
"""
from __future__ import annotations

import platform
from dataclasses import dataclass, field
from pathlib import Path

try:
    from PIL import Image, ImageChops, ImageFilter
except Exception:
    Image = None  # type: ignore[assignment]

MIN_CHARS = 25
# Share of the picture that may be drawn outside the recognised text before
# we assume there is a figure the model needs to see.
MAX_LEFTOVER = 0.012
MIN_CONFIDENCE = 0.45
FORMULA_CHARS = set("∫∑√∂∏≤≥≠≈±∞∈∀∃→⇒πθλμσΔΩ^²³")
LANGUAGES = ["it-IT", "en-US", "fr-FR", "de-DE", "es-ES"]


@dataclass
class Line:
    text: str
    box: tuple[float, float, float, float]  # left, top, right, bottom in pixels
    confidence: float = 1.0


@dataclass
class ScreenText:
    text: str
    lines: list[Line] = field(default_factory=list)


def available() -> bool:
    return Image is not None and platform.system() in ("Darwin", "Windows")


def read_text(image_path: str | Path) -> ScreenText | None:
    """The text of the picture, or None if the picture itself should be sent."""
    if not available():
        return None
    try:
        lines = _recognize(Path(image_path))
        with Image.open(image_path) as image:
            if not text_is_enough(image, lines):
                return None
    except Exception:
        return None
    return ScreenText(join_lines(lines), lines)


def self_test() -> bool:
    """Draw a sentence and read it back."""
    import tempfile

    from PIL import ImageDraw, ImageFont

    image = Image.new("RGB", (900, 200), "white")
    ImageDraw.Draw(image).text((40, 60), "Quale pianeta e il piu grande del sistema?", fill="black", font=ImageFont.load_default(36))
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "test.png"
        image.save(path)
        try:
            return "pianeta" in join_lines(_recognize(path)).lower()
        except Exception:
            return False


def _recognize(path: Path) -> list[Line]:
    return _recognize_macos(path) if platform.system() == "Darwin" else _recognize_windows(path)


def text_is_enough(image, lines: list[Line]) -> bool:
    """True when nothing that matters would be lost by sending only the text."""
    text = join_lines(lines)
    if len(text) < MIN_CHARS or any(ch in FORMULA_CHARS for ch in text):
        return False
    if sum(line.confidence for line in lines) / len(lines) < MIN_CONFIDENCE:
        return False
    return leftover_ink(image, lines) <= MAX_LEFTOVER


def leftover_ink(image, lines: list[Line]) -> float:
    """Share of pixels that differ from their surroundings outside the text."""
    grey = image.convert("L")
    scale = min(1.0, 1000 / max(grey.size))
    if scale < 1.0:
        grey = grey.resize((max(1, int(grey.width * scale)), max(1, int(grey.height * scale))))
    # Edges ignore flat backgrounds and panels but keep drawings and photos.
    edges = ImageChops.difference(grey, grey.filter(ImageFilter.GaussianBlur(2))).point(lambda v: 255 if v > 14 else 0)
    for line in lines:
        left, top, right, bottom = (value * scale for value in line.box)
        pad = max(3, int((bottom - top) * 0.35))
        area = (
            max(0, int(left) - pad), max(0, int(top) - pad),
            min(edges.width, int(right) + pad), min(edges.height, int(bottom) + pad),
        )
        if area[2] > area[0] and area[3] > area[1]:
            edges.paste(0, area)
    return edges.histogram()[255] / (edges.width * edges.height)


def join_lines(lines: list[Line]) -> str:
    """Rebuild rows: pieces at the same height are one row, left to right."""
    rows: list[list[Line]] = []
    for line in sorted((l for l in lines if l.text.strip()), key=lambda l: (l.box[1] + l.box[3]) / 2):
        middle = (line.box[1] + line.box[3]) / 2
        if rows:
            last = rows[-1][-1]
            if abs(middle - (last.box[1] + last.box[3]) / 2) < min(line.box[3] - line.box[1], last.box[3] - last.box[1]) * 0.5:
                rows[-1].append(line)
                continue
        rows.append([line])
    return "\n".join("  ".join(l.text.strip() for l in sorted(row, key=lambda l: l.box[0])) for row in rows)


def _recognize_macos(path: Path) -> list[Line]:
    import Vision
    from Foundation import NSURL

    with Image.open(path) as image:
        width, height = image.size
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setRecognitionLanguages_(LANGUAGES)
    request.setUsesLanguageCorrection_(True)
    handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(NSURL.fileURLWithPath_(str(path)), {})
    ok, error = handler.performRequests_error_([request], None)
    if not ok:
        raise RuntimeError(str(error))
    lines = []
    for observation in request.results() or []:
        candidates = observation.topCandidates_(1)
        if not candidates:
            continue
        box = observation.boundingBox()  # 0..1, origin at the bottom left
        left, bottom = box.origin.x * width, (1 - box.origin.y) * height
        lines.append(
            Line(
                str(candidates[0].string()),
                (left, bottom - box.size.height * height, left + box.size.width * width, bottom),
                float(candidates[0].confidence()),
            )
        )
    return lines


def _recognize_windows(path: Path) -> list[Line]:
    import asyncio

    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter

    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise RuntimeError("no OCR language installed")
    with Image.open(path) as source:
        image = source.convert("RGBA")
    # Small text is read much better when enlarged.
    scale = min(2.0, OcrEngine.max_image_dimension / max(image.size))
    if scale != 1.0:
        image = image.resize((int(image.width * scale), int(image.height * scale)), Image.Resampling.LANCZOS)
    writer = DataWriter()
    writer.write_bytes(image.tobytes())
    bitmap = SoftwareBitmap.create_copy_from_buffer(
        writer.detach_buffer(), BitmapPixelFormat.RGBA8, image.width, image.height
    )

    async def run():
        return await engine.recognize_async(bitmap)

    lines = []
    for line in asyncio.run(run()).lines:
        boxes = [word.bounding_rect for word in line.words]
        if boxes:
            lines.append(
                Line(
                    line.text,
                    (
                        min(b.x for b in boxes) / scale, min(b.y for b in boxes) / scale,
                        max(b.x + b.width for b in boxes) / scale, max(b.y + b.height for b in boxes) / scale,
                    ),
                )
            )
    return lines
