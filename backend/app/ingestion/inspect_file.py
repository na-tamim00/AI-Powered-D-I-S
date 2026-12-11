import warnings
from pathlib import Path

import pymupdf
import xlrd
from PIL import Image

from ..config import Settings
from .sheets import csv_format, csv_rows, xlsx_open
from .types import IngestionError, guard_image, open_image

MIME_TYPES = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".tiff": "image/tiff",
    ".tif": "image/tiff",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    ".csv": "text/csv",
}
IMAGES = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".tiff": "TIFF", ".tif": "TIFF"}
SIGNATURES = {
    ".pdf": (b"%PDF-",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".tiff": (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"),
    ".tif": (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"),
    ".xlsx": (b"PK\x03\x04",),
    ".xls": (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",),
}


def inspect_file(path: Path, extension: str, settings: Settings) -> int:
    with path.open("rb") as stream:
        prefix = stream.read(16)
    if extension in SIGNATURES and not prefix.startswith(SIGNATURES[extension]):
        raise IngestionError("TYPE_MISMATCH")
    if extension == ".csv" and any(prefix.startswith(sig) for sig in SIGNATURES.values()):
        raise IngestionError("TYPE_MISMATCH")

    try:
        count = inspect_content(path, extension, settings)
    except IngestionError:
        raise
    except (Image.DecompressionBombWarning, Image.DecompressionBombError):
        raise IngestionError("IMAGE_LIMIT") from None
    except Exception:
        raise IngestionError("MALFORMED_FILE") from None
    if count < 1:
        raise IngestionError("MALFORMED_FILE")
    if count > settings.document_max_pages:
        raise IngestionError("PAGE_LIMIT")
    return count


def inspect_content(path: Path, extension: str, settings: Settings) -> int:
    if extension == ".pdf":
        with pymupdf.open(path) as document:
            if document.needs_pass or document.xref_get_key(-1, "Encrypt")[0] != "null":
                raise IngestionError("ENCRYPTED_PDF")
            if not document.is_pdf or document.is_repaired:
                raise IngestionError("MALFORMED_FILE")
            return document.page_count
    if extension in IMAGES:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with open_image(path) as image:
                if image.format != IMAGES[extension]:
                    raise IngestionError("TYPE_MISMATCH")
                if image.format != "TIFF":
                    guard_image(*image.size, settings.image_max_pixels)
                    image.load()
                    return 1
                for index in range(settings.document_max_pages + 1):
                    try:
                        image.seek(index)
                    except EOFError:
                        return index
                    guard_image(*image.size, settings.image_max_pixels)
                    if index == 0:
                        image.load()
                raise IngestionError("PAGE_LIMIT")
    if extension == ".xlsx":
        workbook = xlsx_open(path, settings)
        try:
            return len(workbook.worksheets)
        finally:
            workbook.close()
    if extension == ".xls":
        workbook = xlrd.open_workbook(path, on_demand=True)
        try:
            return workbook.nsheets
        finally:
            workbook.release_resources()
    encoding, delimiter = csv_format(path)
    for index, row in csv_rows(path, encoding, delimiter, settings.spreadsheet_max_chars):
        if index > settings.spreadsheet_max_rows or len(row) > settings.spreadsheet_max_columns:
            raise IngestionError("SHEET_LIMIT")
    return 1
