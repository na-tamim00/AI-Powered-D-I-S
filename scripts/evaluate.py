"""Generate a synthetic split and run the actual upload/worker/validation pipeline."""

import argparse
import hashlib
import json
import logging
import os
import platform
import statistics
import subprocess
import sys
from collections import Counter
from importlib.metadata import version
from pathlib import Path
from time import perf_counter
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "backend")]

from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import URL, select

from app.config import Settings
from app.db import create_database_engine, create_session_factory
from app.extraction.service import read_record
from app.ingestion.ocr import TesseractOCR, resolve_tesseract
from app.ingestion.upload import upload_file
from app.ingestion.worker import drain_queue
from app.models import Document, Invoice
from evaluation.dataset import FIELDS, generate, locate_font
from evaluation.scoring import score

PACKAGES = ("fastapi", "pydantic", "SQLAlchemy", "alembic", "PyMuPDF", "pytesseract",
            "Pillow", "google-genai", "openpyxl", "iso4217", "pydantic-settings", "pytest", "python-multipart")


def runtime_info(settings: Settings, font: Path) -> dict:
    try:
        probe = subprocess.run([resolve_tesseract(settings.tesseract_cmd), "--version"], capture_output=True,
                               text=True, timeout=10, encoding="utf-8", errors="replace")
        tesseract = probe.stdout.splitlines()[0] if probe.returncode == 0 and probe.stdout else None
    except (OSError, subprocess.TimeoutExpired):
        tesseract = None
    cpu_model = platform.processor() or None
    cpuinfo = Path("/proc/cpuinfo")
    if not cpu_model and cpuinfo.is_file():
        for line in cpuinfo.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("model name"):
                cpu_model = line.partition(":")[2].strip()
                break
    return {
        "os": platform.platform(), "python": platform.python_version(), "machine": platform.machine(),
        "cpu_model": cpu_model, "logical_cpus_reported_by_os": os.cpu_count(),
        "tesseract": tesseract, "tesseract_languages": settings.tesseract_languages,
        "tesseract_psm": settings.tesseract_psm,
        "font": font.name, "font_sha256": hashlib.sha256(font.read_bytes()).hexdigest(),
        "dependencies": {name: version(name) for name in PACKAGES},
        "provider": "rules", "gemini_model": None,
    }


def peak_rss_mib() -> float | None:
    if sys.platform not in {"linux", "darwin"}:
        return None
    import resource

    scale = 1024 if sys.platform == "linux" else 1024 ** 2
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / scale, 3)


def write_json(path: Path, data: object) -> str:
    payload = (json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    path.write_bytes(payload)
    return hashlib.sha256(payload).hexdigest()


def process_one(settings: Settings, sessions, ocr: TesseractOCR, sample: Path) -> dict:
    started = perf_counter()
    with sample.open("rb") as stream:
        accepted = upload_file(sample.name, stream, uuid4(), settings, sessions)
    result = {"fields": {}, "line_items": [], "issues": [], "pages_done": 0,
              "status": accepted.status, "error_code": accepted.error_code}
    if accepted.document_id is not None:
        drain_queue(settings, sessions, ocr)
        with sessions.begin() as session:
            document = session.get_one(Document, accepted.document_id)
            result.update(status=document.status, pages_done=document.pages_done, error_code=document.error_code)
            invoice = session.scalar(select(Invoice).where(Invoice.document_id == document.id).limit(1))
            if invoice:
                record = read_record(session, invoice)
                result["fields"] = {name: getattr(record.extraction, name).value for name in FIELDS}
                result["line_items"] = [
                    {name: field["value"] for name, field in item.model_dump().items()}
                    for item in record.extraction.line_items
                ]
                result["issues"] = [(issue.code, issue.field) for issue in record.issues]
    result["seconds"] = perf_counter() - started
    return result


def run(args: argparse.Namespace) -> None:
    output = args.output.resolve()
    if output.exists():
        raise SystemExit("Choose a new --output directory. Existing results are kept intact.")
    font = locate_font(args.font)
    output.mkdir(parents=True)
    pairs = generate(args.split, output / "pdfs", font)
    labels_hash = write_json(output / "labels.json", pairs)
    database_url = URL.create("sqlite+pysqlite", database=str(output / "evaluation.sqlite3"))
    local = Settings()
    # Carry over only local OCR installation details. Pin evaluation to English, default
    # layout and offline extraction so machine-local app settings cannot alter scoring.
    settings = Settings(
        _env_file=None, database_url=SecretStr(database_url.render_as_string()),
        upload_dir=output / "uploads", extraction_provider="rules", gemini_api_key=None,
        worker_max_attempts=1, tesseract_cmd=local.tesseract_cmd,
        tesseract_data_dir=local.tesseract_data_dir, tesseract_languages="eng", tesseract_psm=3,
        validation_confidence_threshold=0.70, validation_ocr_threshold=0.65,
        validation_money_tolerances={}, extraction_max_pages=6, extraction_max_chars=16000,
    )
    logging.getLogger("document_intelligence").setLevel(logging.ERROR)
    engine = create_database_engine(settings)
    try:
        migration = Config(str(ROOT / "backend/alembic.ini"))
        with engine.connect() as connection:
            migration.attributes["connection"] = connection
            command.upgrade(migration, "head")
        sessions = create_session_factory(engine)
        ocr = TesseractOCR(settings)
        predictions = {spec["id"]: process_one(settings, sessions, ocr, output / "pdfs" / f"{spec['id']}.pdf")
                       for spec in pairs}
    finally:
        engine.dispose()

    elapsed = sum(row["seconds"] for row in predictions.values())
    pages = sum(row["pages_done"] for row in predictions.values())
    scenarios = Counter(spec["scenario"] for spec in pairs)
    document_types = Counter("scanned" if spec["scanned"] else "digital" for spec in pairs)
    prediction_hash = write_json(output / "predictions.json", predictions)
    metrics = {
        "split": args.split, "fixture_version": 1,
        "labels_sha256": labels_hash, "predictions_sha256": prediction_hash,
        "dataset": {"documents": len(pairs), "pages": sum(spec["pages"] for spec in pairs),
                    "types": dict(document_types), "scenarios": dict(scenarios),
                    "layouts": dict(Counter(spec["layout"] for spec in pairs)),
                    "currencies": dict(Counter(spec["currency"] for spec in pairs))},
        "runtime": runtime_info(settings, font),
        "performance": {"pipeline_seconds": round(elapsed, 6),
                        "median_document_seconds": round(statistics.median(
                            row["seconds"] for row in predictions.values()), 6),
                        "pages_attempted": pages, "pages_per_second": round(pages / elapsed, 6),
                        "peak_python_process_rss_mib": peak_rss_mib()},
        "quality": score(pairs, predictions),
    }
    write_json(output / "metrics.json", metrics)
    print(json.dumps({key: metrics[key] for key in ("split", "dataset", "performance")}, indent=2))
    print(f"Results: {output / 'metrics.json'}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("dev", "test"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--font", type=Path)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
