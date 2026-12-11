from typing import Any, Protocol

import httpx
import httpx2
from google import genai
from google.genai import errors, types
from pydantic import ValidationError

from ..config import Settings
from .grounding import EvidenceIndex, rule_extract
from .prompt import SYSTEM_INSTRUCTION, document_payload
from .schema import InvoiceExtraction, SourcePage

MAX_RESPONSE_CHARS = 120_000


class ProviderError(Exception):
    """Safe machine-readable error for the caller."""


class LLMClient(Protocol):
    def extract(self, pages: tuple[SourcePage, ...]) -> InvoiceExtraction:
        ...


def parse_response(text: str | None) -> InvoiceExtraction:
    if not text or len(text) > MAX_RESPONSE_CHARS:
        raise ProviderError("MALFORMED_OUTPUT")
    try:
        return InvoiceExtraction.model_validate_json(text, strict=True)
    except ValidationError:
        raise ProviderError("MALFORMED_OUTPUT") from None


class MockLLMClient:
    def __init__(self, response: str) -> None:
        self.response = response

    def extract(self, pages: tuple[SourcePage, ...]) -> InvoiceExtraction:
        return parse_response(self.response)


class RuleBasedExtractor:
    def extract(self, pages: tuple[SourcePage, ...]) -> InvoiceExtraction:
        return rule_extract(EvidenceIndex.build(pages))


def response_schema() -> dict[str, Any]:
    schema = InvoiceExtraction.model_json_schema()
    for field in schema["$defs"]["ExtractedField"]["properties"].values():
        for option in field.get("anyOf", []):
            option.pop("maxLength", None)
    return schema


class GeminiClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def extract(self, pages: tuple[SourcePage, ...]) -> InvoiceExtraction:
        settings = self.settings
        api_key = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else ""
        model = settings.gemini_model.strip()
        if not api_key.strip() or not model:
            raise ProviderError("GEMINI_NOT_CONFIGURED")
        if (len(pages) > settings.extraction_max_pages
                or sum(len(page.text) for page in pages) > settings.extraction_max_chars):
            raise ProviderError("SEGMENT_LIMIT")

        options = types.HttpOptions(
            timeout=settings.gemini_timeout_seconds * 1000,
            retry_options=types.HttpRetryOptions(
                attempts=2, http_status_codes=[408, 429, 500, 502, 503, 504, 529],
                initial_delay=1, max_delay=2, jitter=0.25,
            ),
        )
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            response_mime_type="application/json",
            response_json_schema=response_schema(),
            max_output_tokens=12000,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        try:
            with genai.Client(api_key=api_key, enterprise=False, http_options=options) as client:
                response = client.models.generate_content(
                    model=model, contents=document_payload(pages), config=config,
                )
            if not response.candidates or response.candidates[0].finish_reason != types.FinishReason.STOP:
                raise ProviderError("MALFORMED_OUTPUT")
            return parse_response(response.text)
        except errors.APIError as exc:
            code = "GEMINI_RATE_LIMIT" if exc.code == 429 else "GEMINI_REQUEST_FAILED"
            raise ProviderError(code) from None
        except (httpx.HTTPError, httpx2.HTTPError, OSError, ValueError, ImportError):
            raise ProviderError("GEMINI_REQUEST_FAILED") from None
