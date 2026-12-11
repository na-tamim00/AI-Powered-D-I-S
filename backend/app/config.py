import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ROOT_ENV = PROJECT_ROOT / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT_ENV, env_file_encoding="utf-8")

    cors_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]
    admin_api_key: SecretStr | None = None
    worker_max_attempts: int = Field(default=3, ge=1, le=6)
    worker_retry_base_seconds: int = Field(default=5, ge=1, le=60)
    worker_stale_seconds: int = Field(default=300, ge=1)
    worker_poll_seconds: float = Field(default=1.0, gt=0, le=60)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    database_url: SecretStr | None = None
    upload_dir: Path = Path("data/uploads")
    upload_max_bytes: int = Field(default=20 * 1024 * 1024, gt=0)
    upload_batch_max_bytes: int = Field(default=48 * 1024 * 1024, gt=0)
    upload_max_files: int = Field(default=10, gt=0)
    document_max_pages: int = Field(default=1000, gt=0)
    image_max_pixels: int = Field(default=16_000_000, gt=0)
    spreadsheet_max_rows: int = Field(default=5000, gt=0)
    spreadsheet_max_columns: int = Field(default=128, gt=0)
    spreadsheet_max_chars: int = Field(default=500_000, gt=0)
    xlsx_max_expanded_bytes: int = Field(default=32 * 1024 * 1024, gt=0)
    tesseract_cmd: str = "tesseract"
    tesseract_languages: str = Field(default="eng", pattern=r"^[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*$")
    tesseract_data_dir: Path | None = None
    tesseract_timeout_seconds: int = Field(default=30, gt=0)
    tesseract_psm: int = Field(default=3, ge=3, le=13)
    extraction_provider: Literal["auto", "gemini", "rules"] = "auto"
    gemini_api_key: SecretStr | None = None
    gemini_model: str = Field(default="", max_length=128)
    gemini_timeout_seconds: int = Field(default=20, ge=1, le=90)
    extraction_max_pages: int = Field(default=6, ge=1, le=12)
    extraction_max_chars: int = Field(default=16000, ge=256, le=32000)

    validation_confidence_threshold: float = Field(default=0.70, ge=0, le=1)
    validation_ocr_threshold: float = Field(default=0.65, ge=0, le=1)
    validation_money_tolerances: dict[str, str] = Field(default_factory=dict)

    @field_validator("cors_origins")
    @classmethod
    def restrict_origins(cls, origins: list[str]) -> list[str]:
        for origin in origins:
            if not re.fullmatch(r"https?://[^/\s?#*@]+", origin):
                raise ValueError("Use explicit HTTP(S) browser origins without a trailing slash.")
        return origins

    @field_validator("validation_money_tolerances")
    @classmethod
    def validate_money_tolerances(cls, value: dict[str, str]) -> dict[str, str]:
        for currency, tolerance in value.items():
            try:
                amount = Decimal(tolerance)
            except InvalidOperation:
                raise ValueError("Money tolerances must be decimal strings.") from None
            if (not re.fullmatch(r"[A-Z]{3}", currency) or len(tolerance) > 32
                    or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", tolerance)
                    or not amount.is_finite()):
                raise ValueError("Use currency codes and nonnegative plain decimal strings.")
        return value
