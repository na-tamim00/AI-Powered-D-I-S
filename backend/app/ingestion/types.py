from dataclasses import dataclass, field
from typing import Any

from PIL import Image

ERROR_MESSAGES = {
    "UNSUPPORTED_EXTENSION": "The filename extension is unsupported.",
    "EMPTY_FILE": "The file is empty.",
    "FILE_TOO_LARGE": "The file exceeds the configured byte limit.",
    "TYPE_MISMATCH": "The file content does not match its extension.",
    "MALFORMED_FILE": "The file could not be opened or decoded.",
    "ENCRYPTED_PDF": "Encrypted PDFs are unsupported.",
    "PAGE_LIMIT": "The document exceeds the configured page or sheet limit.",
    "IMAGE_LIMIT": "The image exceeds the configured pixel or dimension limit.",
    "WORKBOOK_LIMIT": "The workbook exceeds the configured expansion limit.",
    "SHEET_LIMIT": "The sheet exceeds the configured row, column, or text limit.",
    "OCR_UNAVAILABLE": "Tesseract could not be started.",
    "OCR_LANGUAGE_MISSING": "Install the configured Tesseract language packs (ben for Bengali).",
    "OCR_FAILED": "OCR failed or reached its time limit.",
    "PAGE_FAILED": "The source page or sheet could not be parsed.",
    "STORAGE_ERROR": "The upload could not be saved.",
    "PROCESSING_FAILED": "One or more source units failed.",
}


class IngestionError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(ERROR_MESSAGES[code])


@dataclass(frozen=True)
class OcrResult:
    text: str
    confidence: float | None


@dataclass(frozen=True)
class ParsedPage:
    number: int
    method: str
    text: str = ""
    confidence: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


def guard_image(width: int, height: int, limit: int) -> None:
    if not (0 < width <= 20_000 and 0 < height <= 20_000 and width * height <= limit):
        raise IngestionError("IMAGE_LIMIT")


def open_image(path: Any) -> Image.Image:
    try:
        return Image.open(path)
    except (Image.DecompressionBombWarning, Image.DecompressionBombError):
        raise IngestionError("IMAGE_LIMIT") from None
