import os
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path
from statistics import mean

import pytesseract
from PIL import Image, ImageOps

from ..config import Settings
from .types import IngestionError, OcrResult


def resolve_tesseract(command: str) -> str:
    if command != "tesseract":
        return command
    if executable := shutil.which(command):
        return executable
    if program_files := os.environ.get("ProgramFiles"):
        standard_path = Path(program_files) / "Tesseract-OCR" / "tesseract.exe"
        if standard_path.is_file():
            return str(standard_path)
    return command


class TesseractOCR:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.checked = False
        self.command = resolve_tesseract(settings.tesseract_cmd)

    def __call__(self, image: Image.Image) -> OcrResult:
        pytesseract.pytesseract.tesseract_cmd = self.command
        os.environ.setdefault("OMP_THREAD_LIMIT", "1")
        directory = self.settings.tesseract_data_dir
        previous_prefix = os.environ.get("TESSDATA_PREFIX")
        if directory:
            os.environ["TESSDATA_PREFIX"] = str(directory)
        try:
            if not self.checked:
                command = [self.command, "--list-langs"]
                probe = subprocess.run(
                    command, capture_output=True, text=True, encoding="utf-8",
                    errors="replace", timeout=self.settings.tesseract_timeout_seconds,
                )
                languages = set(probe.stdout.splitlines())
                if not set(self.settings.tesseract_languages.split("+")) <= languages:
                    raise IngestionError("OCR_LANGUAGE_MISSING")
                self.checked = True

            with ImageOps.exif_transpose(image) as oriented, oriented.convert("L") as grayscale:
                data = pytesseract.image_to_data(
                    grayscale,
                    lang=self.settings.tesseract_languages,
                    config=f"--psm {self.settings.tesseract_psm}",
                    output_type=pytesseract.Output.DICT,
                    timeout=self.settings.tesseract_timeout_seconds,
                )
        except (pytesseract.TesseractNotFoundError, FileNotFoundError, PermissionError):
            raise IngestionError("OCR_UNAVAILABLE") from None
        except (RuntimeError, OSError, subprocess.TimeoutExpired):
            raise IngestionError("OCR_FAILED") from None
        finally:
            if directory:
                if previous_prefix is None:
                    os.environ.pop("TESSDATA_PREFIX", None)
                else:
                    os.environ["TESSDATA_PREFIX"] = previous_prefix

        lines: dict[tuple[int, int, int], list[str]] = defaultdict(list)
        scores: list[float] = []
        for index, word in enumerate(data["text"]):
            score = float(data["conf"][index])
            if not word.strip() or not 0 <= score <= 100:
                continue
            key = (data["block_num"][index], data["par_num"][index], data["line_num"][index])
            lines[key].append(word.strip())
            scores.append(score / 100)
        return OcrResult("\n".join(" ".join(line) for line in lines.values()),
                         mean(scores) if scores else None)
