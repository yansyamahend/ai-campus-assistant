from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
import json
import logging
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryFile
from threading import BoundedSemaphore

from .ai_service import ChatError
from .tutor_pdf_worker import MAX_OUTPUT_BYTES, MAX_PAGES, MAX_PAGE_TEXT_BYTES


WORKER = Path(__file__).with_name("tutor_pdf_worker.py").resolve()
logger = logging.getLogger(__name__)
PARSE_TIMEOUT = 6
PARSER_SLOTS = BoundedSemaphore(2)
PDF_ERRORS = {
    "encrypted": ("Encrypted PDFs are unsupported. Choose an unencrypted copy.", 422),
    "malformed": ("This file could not be read as a valid PDF.", 422),
    "unsupported": ("This PDF uses an unsupported feature. Try a plain text-based PDF.", 422),
    "pages": ("Choose a PDF with at most 20 pages.", 422),
    "no_text": ("This PDF has no extractable text. Scanned or image-only PDFs need a text version.", 422),
    "resources": ("This PDF exceeded the extraction limits. Try a simpler PDF.", 422),
    "unavailable": ("PDF extraction is temporarily unavailable.", 503),
}
PDF_REASON_CODES = {
    "encrypted": "PDF_ENCRYPTED",
    "malformed": "PDF_MALFORMED",
    "unsupported": "PDF_UNSUPPORTED",
    "pages": "PDF_PAGE_LIMIT",
    "no_text": "PDF_NO_TEXT",
    "resources": "PDF_RESOURCE_LIMIT",
    "unavailable": "PDF_EXTRACTION_UNAVAILABLE",
}


@dataclass(frozen=True)
class Page:
    number: int
    text: str
    truncated: bool
    math_uncertain: bool = False


@dataclass(frozen=True)
class Document:
    page_count: int
    pages: tuple[Page, ...]


def parser_available():
    if sys.platform != "linux":
        return False
    try:
        installed = version("pypdf")
    except PackageNotFoundError:
        return False
    match = re.fullmatch(r"7\.([0-9]+)\.([0-9]+)(?:\.post[0-9]+)?", installed)
    return match is not None and (int(match[1]), int(match[2])) >= (3, 1)


def _fail(code):
    reason = PDF_REASON_CODES[code]
    logger.warning("%s", reason, extra={"reason_code": reason})
    raise ChatError(*PDF_ERRORS[code])


def extract_pdf(raw):
    if not parser_available():
        _fail("unavailable")
    if not PARSER_SLOTS.acquire(blocking=False):
        logger.warning("PDF_EXTRACTION_BUSY", extra={"reason_code": "PDF_EXTRACTION_BUSY"})
        raise ChatError("PDF extraction is busy. Try again shortly.", 503, 2)
    try:
        # The upload travels via stdin. Only the bounded output uses an OS
        # temporary file, which closes on every exit path.
        with TemporaryFile("w+b") as output:
            child = subprocess.run(
                [sys.executable, "-I", "-B", str(WORKER)], input=raw, stdout=output,
                stderr=subprocess.DEVNULL, cwd="/", close_fds=True, timeout=PARSE_TIMEOUT,
                env={"LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
            )
            if child.returncode != 0:
                _fail("resources" if child.returncode < 0 else "unavailable")
            output.seek(0)
            encoded = output.read(MAX_OUTPUT_BYTES + 1)
            if len(encoded) > MAX_OUTPUT_BYTES:
                _fail("resources")
            payload = json.loads(encoded)
    except subprocess.TimeoutExpired:
        logger.warning("PDF_EXTRACTION_TIMEOUT", extra={"reason_code": "PDF_EXTRACTION_TIMEOUT"})
        raise ChatError("PDF extraction took too long. Try a simpler PDF.", 422) from None
    except (OSError, ValueError, RecursionError):
        _fail("unavailable")
    finally:
        PARSER_SLOTS.release()

    try:
        if isinstance(payload, dict) and payload.keys() == {"error"}:
            code = payload["error"]
            _fail(code if isinstance(code, str) and code in PDF_ERRORS else "unavailable")
        if not isinstance(payload, dict) or payload.keys() != {"page_count", "pages"}:
            _fail("unavailable")
        count, items = payload["page_count"], payload["pages"]
        if (type(count) is not int or not 1 <= count <= MAX_PAGES
                or not isinstance(items, list) or not 1 <= len(items) <= count):
            _fail("unavailable")
        pages = tuple(Page(item["page"], item["text"], item["truncated"], item["math_uncertain"]) for item in items)
        if any(type(page.number) is not int or not 1 <= page.number <= count
               or not isinstance(page.text, str) or not 0 < len(page.text.encode("utf-8")) <= MAX_PAGE_TEXT_BYTES
               or type(page.truncated) is not bool or type(page.math_uncertain) is not bool for page in pages):
            _fail("unavailable")
        if [page.number for page in pages] != sorted({page.number for page in pages}):
            _fail("unavailable")
    except (KeyError, TypeError, ValueError):
        _fail("unavailable")
    return Document(count, pages)
