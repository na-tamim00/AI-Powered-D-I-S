from collections.abc import Callable, Iterator
from pathlib import Path

import pymupdf
from PIL import Image

from ..config import Settings
from .types import IngestionError, OcrResult, ParsedPage, guard_image, open_image

OCR = Callable[[Image.Image], OcrResult]


def pdf_pages(path: Path, settings: Settings, ocr: OCR) -> Iterator[ParsedPage]:
    with pymupdf.open(path) as document:
        for index in range(document.page_count):
            number = index + 1
            try:
                page = document[index]
                text = page.get_text(sort=True).strip()
                if text:
                    result = ParsedPage(number, "digital", text)
                elif not page.get_bboxlog():
                    result = ParsedPage(number, "blank")
                else:
                    matrix = pymupdf.Matrix(2.5, 2.5)
                    bounds = (page.rect * matrix).irect
                    guard_image(bounds.width, bounds.height, settings.image_max_pixels)
                    pixmap = page.get_pixmap(matrix=matrix, colorspace=pymupdf.csGRAY, alpha=False)
                    with Image.frombytes("L", (pixmap.width, pixmap.height), pixmap.samples) as image:
                        recognized = ocr(image)
                    del pixmap
                    result = ParsedPage(number, "ocr", recognized.text, recognized.confidence,
                                        metadata={"source_type": "pdf_image"})
            except IngestionError as exc:
                result = ParsedPage(number, "failed", error=exc.code)
            except (RuntimeError, OSError, ValueError, OverflowError):
                result = ParsedPage(number, "failed", error="PAGE_FAILED")
            yield result


def image_pages(path: Path, count: int, settings: Settings, ocr: OCR) -> Iterator[ParsedPage]:
    with open_image(path) as image:
        for index in range(count):
            try:
                image.seek(index)
                guard_image(*image.size, settings.image_max_pixels)
                recognized = ocr(image)
                result = ParsedPage(index + 1, "ocr", recognized.text, recognized.confidence,
                                    metadata={"source_type": "image"})
            except IngestionError as exc:
                result = ParsedPage(index + 1, "failed", error=exc.code)
            except (OSError, EOFError, RuntimeError, ValueError):
                result = ParsedPage(index + 1, "failed", error="PAGE_FAILED")
            yield result
