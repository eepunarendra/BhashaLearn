"""Document & Image extraction service for BhashaLearn.

Supports:
1. Digital PDFs -> fast local text extraction via `pypdf` (zero API cost).
2. Scanned / handwritten PDFs -> automatic fallback to Sarvam Vision OCR (`doc_ai.parse`).
3. Images (.png, .jpg, .jpeg, .webp) -> Sarvam Vision OCR across EN, TE, and HI.
"""

from __future__ import annotations

import io
import logging
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pypdf import PdfReader

logger = logging.getLogger(__name__)

ALLOWED_PDF_EXTS = {".pdf"}
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
ALLOWED_EXTENSIONS = ALLOWED_PDF_EXTS | ALLOWED_IMAGE_EXTS

MAX_EXTRACTED_CHARS = 24000
MAX_LOCAL_PDF_PAGES = 40
OCR_POLL_TIMEOUT_SECONDS = 90
OCR_POLL_INTERVAL_SECONDS = 2.5


class DocumentError(Exception):
    """User-facing error raised when a PDF or image cannot be processed."""


@dataclass(frozen=True)
class ExtractedDocument:
    """Normalized result returned after reading a PDF or image."""

    filename: str
    file_type: str             # "pdf" | "image"
    page_count: int
    extraction_method: str     # "pypdf" | "sarvam_ocr"
    text: str
    truncated: bool = False


def _clean_extracted_text(raw: str) -> tuple[str, bool]:
    text = (raw or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    # Collapse excessive blank lines while keeping paragraph structure
    lines = [line.rstrip() for line in text.split("\n")]
    compact: list[str] = []
    blank_run = 0
    for line in lines:
        if not line.strip():
            blank_run += 1
            if blank_run <= 2:
                compact.append("")
        else:
            blank_run = 0
            compact.append(line)
    cleaned = "\n".join(compact).strip()
    truncated = False
    if len(cleaned) > MAX_EXTRACTED_CHARS:
        cleaned = cleaned[:MAX_EXTRACTED_CHARS].rsplit(" ", 1)[0] + "\n\n[...document truncated for length...]"
        truncated = True
    return cleaned, truncated


def _guess_mime(filename: str, fallback: str = "application/octet-stream") -> str:
    ext = Path(filename).suffix.lower()
    mapping = {
        ".pdf": "application/pdf",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    }
    return mapping.get(ext, fallback)


def _extract_pdf_local(file_bytes: bytes) -> tuple[str, int]:
    """Extract embedded text from a digital PDF quickly via pypdf."""
    reader = PdfReader(io.BytesIO(file_bytes))
    total_pages = len(reader.pages)
    if total_pages == 0:
        return "", 0
    pages_to_read = min(total_pages, MAX_LOCAL_PDF_PAGES)
    chunks: list[str] = []
    for i in range(pages_to_read):
        page_text = (reader.pages[i].extract_text() or "").strip()
        if page_text:
            chunks.append(f"--- Page {i + 1} ---\n{page_text}")
    return "\n\n".join(chunks), total_pages


def _extract_via_sarvam_ocr(
    client: Any,
    file_bytes: bytes,
    filename: str,
    mime_type: str,
    language_hint: str = "en",
) -> str:
    """Use Sarvam Vision OCR (`doc_ai.parse`) for images and scanned PDFs."""
    bcp47_map = {
        "en": "en-IN",
        "te": "te-IN",
        "hi": "hi-IN",
        "ta": "ta-IN",
        "kn": "kn-IN",
        "ml": "ml-IN",
        "bn": "bn-IN",
        "mr": "mr-IN",
    }
    lang_code = bcp47_map.get((language_hint or "en").lower(), "en-IN")

    try:
        job = client.doc_ai.parse(
            file=[(filename, file_bytes, mime_type)],
            language=lang_code,
            output_format="md",
            content_type="mixed",
        )
    except Exception as exc:
        raise DocumentError(f"Sarvam Vision OCR could not start processing this file: {exc}") from exc

    job_id = getattr(job, "job_id", None)
    if not job_id:
        raise DocumentError("Sarvam Vision OCR did not return a job ID.")

    deadline = time.monotonic() + OCR_POLL_TIMEOUT_SECONDS
    status = "pending"
    while time.monotonic() < deadline:
        try:
            st = client.doc_ai.get_status(job_id=job_id)
            status = str(getattr(st, "status", "")).lower()
        except Exception as exc:
            raise DocumentError(f"Could not check OCR status: {exc}") from exc

        if status in {"completed", "partially_completed"}:
            break
        if status in {"failed", "rejected"}:
            err_obj = getattr(st, "error", None)
            detail = f" ({err_obj})" if err_obj else ""
            raise DocumentError(f"OCR processing failed with status '{status}'{detail}.")
        time.sleep(OCR_POLL_INTERVAL_SECONDS)
    else:
        raise DocumentError("OCR processing took too long and timed out. Please try a clearer or smaller file.")

    try:
        dl = client.doc_ai.get_download_url(job_id=job_id)
        url = getattr(dl, "url", None)
        headers = getattr(dl, "headers", None) or {}
        if not url:
            raise DocumentError("Sarvam Vision OCR did not return a download URL.")
        req = urllib.request.Request(url, headers=dict(headers), method=getattr(dl, "method", "GET") or "GET")
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = resp.read()
    except DocumentError:
        raise
    except Exception as exc:
        raise DocumentError(f"Could not download OCR output: {exc}") from exc

    # Output may be a ZIP containing .md files, or raw UTF-8 markdown/text
    if payload[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(payload)) as zf:
            md_files = sorted(n for n in zf.namelist() if n.lower().endswith((".md", ".txt")))
            if not md_files:
                raise DocumentError("OCR archive did not contain readable text files.")
            texts = [zf.read(name).decode("utf-8", errors="replace").strip() for name in md_files]
            return "\n\n".join(t for t in texts if t)

    return payload.decode("utf-8", errors="replace").strip()


def process_uploaded_file(
    file_bytes: bytes,
    filename: str,
    mime_type: str | None = None,
    language_hint: str = "en",
    sarvam_client: Any | None = None,
) -> ExtractedDocument:
    """Validate and extract readable text from an uploaded PDF or image."""
    safe_name = Path(filename or "upload").name
    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise DocumentError("Unsupported file type. Please upload a PDF, PNG, JPG, JPEG, or WebP file.")
    if not file_bytes:
        raise DocumentError("The uploaded file appears to be empty.")

    resolved_mime = _guess_mime(safe_name, fallback=mime_type or "application/octet-stream")

    if ext in ALLOWED_PDF_EXTS:
        try:
            raw_text, page_count = _extract_pdf_local(file_bytes)
        except Exception as exc:
            logger.warning("pypdf failed on '%s': %s; falling back to OCR if available.", safe_name, exc)
            raw_text, page_count = "", 0

        # If digital text is rich enough, return immediately (fast & free!)
        if len(raw_text.strip()) >= 80:
            cleaned, truncated = _clean_extracted_text(raw_text)
            return ExtractedDocument(
                filename=safe_name,
                file_type="pdf",
                page_count=max(1, page_count),
                extraction_method="pypdf",
                text=cleaned,
                truncated=truncated,
            )

        # Otherwise treat as a scanned/handwritten PDF and use Sarvam Vision OCR
        if sarvam_client is None:
            raise DocumentError(
                "This PDF looks like a scanned document with no selectable text, and Sarvam AI OCR is not configured."
            )
        ocr_text = _extract_via_sarvam_ocr(sarvam_client, file_bytes, safe_name, resolved_mime, language_hint)
        cleaned, truncated = _clean_extracted_text(ocr_text)
        if not cleaned:
            raise DocumentError("Could not extract readable text from this scanned PDF.")
        return ExtractedDocument(
            filename=safe_name,
            file_type="pdf",
            page_count=max(1, page_count),
            extraction_method="sarvam_ocr",
            text=cleaned,
            truncated=truncated,
        )

    # Image file (.png, .jpg, .jpeg, .webp) -> Sarvam Vision OCR
    if sarvam_client is None:
        raise DocumentError("Sarvam AI API key is required to read uploaded images.")
    ocr_text = _extract_via_sarvam_ocr(sarvam_client, file_bytes, safe_name, resolved_mime, language_hint)
    cleaned, truncated = _clean_extracted_text(ocr_text)
    if not cleaned:
        raise DocumentError(
            "Could not detect readable text in this image. Try uploading a sharper, well-lit photo."
        )
    return ExtractedDocument(
        filename=safe_name,
        file_type="image",
        page_count=1,
        extraction_method="sarvam_ocr",
        text=cleaned,
        truncated=truncated,
    )
