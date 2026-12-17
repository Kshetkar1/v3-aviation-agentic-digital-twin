"""Opt-in, local PDF text extraction. This module does not admit a source.

Only the fixed native worker parses PDF bytes. Parent process monitors and kills
its process group on cancellation/resource limits. macOS system Vision OCR may
use helper services: the RSS limit covers the worker, not total system memory.
"""
from __future__ import annotations
from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import signal
import stat
import subprocess
import tempfile
import time
import unicodedata

MAX_INPUT = 10 * 1024 * 1024
MAX_OUTPUT = 8 * 1024 * 1024
MAX_RSS = 512 * 1024 * 1024
MAX_TEXT = 2_000_000
MAX_SCREENING = 4_000_000
PROFILE = "isolated_native_v1"
WORKER_SOURCE = Path(__file__).with_name("native_pdf_worker.m")
CACHE_ROOT = Path(__file__).resolve().parents[1] / "runtime/source_pdf_worker"


class PDFExtractionError(ValueError):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _safe(path):
    path = Path(os.path.abspath(path))
    # Canonical macOS aliases are the only accepted ancestor aliases.
    for prefix in ("/var", "/tmp"):
        if str(path) == prefix or str(path).startswith(prefix + "/"):
            target = Path(prefix).resolve()
            if str(target) == "/private" + prefix:
                path = target / path.relative_to(prefix)
    for item in (path, *path.parents):
        if item.is_symlink():
            raise PDFExtractionError("pdf_worker_storage_unsafe")
    if path.exists() and not (path.is_dir() or path.is_file()):
        raise PDFExtractionError("pdf_worker_storage_unsafe")
    return path


def _environment(tmp):
    return {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(tmp),
            "TMPDIR": str(tmp), "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8"}


def _worker(cancelled=None, deadline=None):
    if platform.system() != "Darwin" or not Path("/usr/bin/sandbox-exec").is_file() or not Path("/usr/bin/clang").is_file():
        raise PDFExtractionError("pdf_extractor_unavailable")
    source = _safe(WORKER_SOURCE)
    try:
        raw = source.read_bytes()
        arm = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.optional.arm64"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=2, env={"PATH": "/usr/bin:/bin"}).stdout.strip() == b"1"
        target_arch = "arm64" if arm else "x86_64"
        identity = _digest(raw + platform.mac_ver()[0].encode() + target_arch.encode())
        root = _safe(CACHE_ROOT)
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory = _safe(root / identity)
        directory.mkdir(mode=0o700, exist_ok=True)
        lock_path = _safe(directory / "build.lock")
        descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(descriptor, "a+b") as lock:
            lock_started = time.monotonic()
            while True:
                if cancelled is not None and cancelled():
                    raise PDFExtractionError("pdf_cancelled")
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() - lock_started > 60 or (deadline is not None and time.monotonic() >= deadline):
                        raise PDFExtractionError("pdf_extractor_unavailable")
                    time.sleep(.05)
            executable = _safe(directory / "worker")
            manifest_path = _safe(directory / "manifest.json")
            if executable.exists() or manifest_path.exists():
                try:
                    manifest = json.loads(manifest_path.read_text())
                    actual = _digest(executable.read_bytes())
                    if manifest != {"source_sha256": _digest(raw), "worker_sha256": actual, "identity": identity}:
                        raise ValueError()
                    if not stat.S_ISREG(executable.stat().st_mode) or executable.stat().st_nlink != 1:
                        raise ValueError()
                except (OSError, ValueError, TypeError):
                    raise PDFExtractionError("pdf_worker_integrity_failed") from None
            else:
                with tempfile.TemporaryDirectory(dir=directory, prefix="build-") as temporary:
                    temp = _safe(temporary)
                    target = temp / "worker"
                    compiler = None
                    try:
                        compiler = subprocess.Popen(["/usr/bin/clang", "-arch", target_arch, "-O2", "-fobjc-arc", "-framework", "Foundation", "-framework", "PDFKit", "-framework", "Vision", "-framework", "CoreGraphics", "-framework", "AppKit", str(source), "-o", str(target)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=_environment(temp), start_new_session=True)
                        began = time.monotonic()
                        while compiler.poll() is None:
                            if cancelled is not None and cancelled():
                                raise PDFExtractionError("pdf_cancelled")
                            if time.monotonic() - began > 60 or (deadline is not None and time.monotonic() >= deadline):
                                raise PDFExtractionError("pdf_extractor_unavailable")
                            time.sleep(.05)
                    except OSError:
                        raise PDFExtractionError("pdf_extractor_unavailable") from None
                    finally:
                        if compiler is not None:
                            _kill(compiler)
                    if compiler.returncode or not target.is_file():
                        raise PDFExtractionError("pdf_extractor_unavailable")
                    binary_hash = _digest(target.read_bytes())
                    os.chmod(target, 0o500)
                    os.replace(target, executable)
                    manifest = {"source_sha256": _digest(raw), "worker_sha256": binary_hash, "identity": identity}
                    staged = temp / "manifest.json"
                    staged.write_text(json.dumps(manifest, sort_keys=True))
                    os.chmod(staged, 0o400)
                    os.replace(staged, manifest_path)
        return executable, manifest
    except PDFExtractionError:
        raise
    except OSError:
        raise PDFExtractionError("pdf_worker_storage_unavailable") from None


def _profile(executable, temp):
    # Deny-by-default: worker sees its input/output directory and system code,
    # not the application runtime, corpus, credentials, or user home.
    def quote(path):
        return json.dumps(str(path))
    roots = ["/System", "/usr", "/bin", "/sbin", "/Library/Apple", "/Library/Preferences", "/private/var/db", "/private/etc"]
    reads = " ".join("(subpath " + quote(p) + ")" for p in roots)
    return ('(version 1)(deny default)(allow process*)(allow sysctl-read)(allow mach-lookup)(allow ipc-posix-shm)'
            '(allow file-read* ' + reads + ' (literal "/") (subpath ' + quote(Path(executable).parent) + ') (subpath ' + quote(temp) + ') (literal "/dev/urandom") (literal "/dev/null"))'
            '(allow file-write* (subpath ' + quote(temp) + ') (literal "/dev/null"))'
            '(allow iokit-open (iokit-user-client-class "IOSurfaceRootUserClient") (iokit-user-client-class "AGXDeviceUserClient") (iokit-user-client-class "H1xANELoadBalancerDirectPathClient"))'
            '(deny network*)')



def _kill(process):
    if process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()


def _rss(pid):
    try:
        r = subprocess.run(["/bin/ps", "-o", "rss=", "-p", str(pid)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=1, env={"PATH": "/usr/bin:/bin"})
        return int(r.stdout.strip()) * 1024
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return 0


@contextmanager
def _execution_slot(deadline, cancelled):
    root = _safe(CACHE_ROOT)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock_path = _safe(root / "execution.lock")
    descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(descriptor, "a+b") as lock:
        while True:
            if cancelled is not None and cancelled():
                raise PDFExtractionError("pdf_cancelled")
            if time.monotonic() >= deadline:
                raise PDFExtractionError("pdf_timeout")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                time.sleep(.05)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _run(executable, body, timeout_seconds, cancelled, pages=None):
    root = _safe(CACHE_ROOT)
    with tempfile.TemporaryDirectory(dir=root, prefix="request-") as temporary:
        temp = _safe(temporary)
        source = temp / "input.pdf"
        source.write_bytes(body)
        os.chmod(source, 0o400)
        output = temp / "output.ndjson"
        start = time.monotonic()
        peak_rss = 0
        process = None
        try:
            with output.open("wb") as out:
                process = subprocess.Popen(["/usr/bin/sandbox-exec", "-p", _profile(executable, temp), str(executable), str(source), *([",".join(str(p) for p in pages)] if pages is not None else [])], stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.DEVNULL, env=_environment(temp), cwd=temp, start_new_session=True)
                while process.poll() is None:
                    if cancelled is not None and cancelled():
                        raise PDFExtractionError("pdf_cancelled")
                    if time.monotonic() - start >= timeout_seconds:
                        raise PDFExtractionError("pdf_timeout")
                    peak_rss = max(peak_rss, _rss(process.pid))
                    if peak_rss > MAX_RSS or output.stat().st_size >= MAX_OUTPUT:
                        raise PDFExtractionError("pdf_capacity_limit")
                    time.sleep(0.05)
            if cancelled is not None and cancelled():
                raise PDFExtractionError("pdf_cancelled")
            data = output.read_bytes()
            if len(data) >= MAX_OUTPUT:
                raise PDFExtractionError("pdf_capacity_limit")
            try:
                rows = [json.loads(line) for line in data.splitlines()]
            except (ValueError, UnicodeError):
                raise PDFExtractionError("pdf_worker_failed") from None
            errors = [row for row in rows if isinstance(row, dict) and row.get("kind") == "error"]
            if errors:
                allowed = {"pdf_encrypted", "pdf_active_content", "pdf_unreadable", "pdf_capacity_limit", "pdf_ocr_failed", "pdf_invalid_pages"}
                reason = errors[0].get("reason")
                raise PDFExtractionError(reason if reason in allowed else "pdf_worker_failed")
            if process.returncode != 0:
                raise PDFExtractionError("pdf_worker_failed")
            return rows, {"wall_seconds": round(time.monotonic() - start, 3), "peak_worker_rss_bytes": peak_rss}
        except PDFExtractionError:
            raise
        except OSError:
            raise PDFExtractionError("pdf_worker_failed") from None
        finally:
            if process is not None:
                _kill(process)


def _normal(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _assemble(rows, manifest, metrics, body, pages=None):
    if not rows or any(not isinstance(r, dict) or r.get("kind") not in {"header", "page", "complete"} for r in rows):
        raise PDFExtractionError("pdf_worker_failed")
    headers = [r for r in rows if isinstance(r, dict) and r.get("kind") == "header"]
    done = [r for r in rows if isinstance(r, dict) and r.get("kind") == "complete"]
    page_rows = [r for r in rows if isinstance(r, dict) and r.get("kind") == "page"]
    if len(headers) != 1 or len(done) != 1 or rows[0] != headers[0] or rows[-1] != done[0]:
        raise PDFExtractionError("pdf_worker_failed")
    expected = headers[0].get("pages")
    document_pages = headers[0].get("document_pages")
    selected = headers[0].get("page_numbers")
    scope = "selected_pages" if pages is not None else "whole_document"
    if type(document_pages) is not int or not 1 <= document_pages <= 150:
        raise PDFExtractionError("pdf_worker_failed")
    requested = list(pages) if pages is not None else list(range(1, document_pages + 1))
    if (type(expected) is not int or not 1 <= expected <= document_pages or expected != len(requested)
            or type(selected) is not list or any(type(p) is not int for p in selected)
            or selected != requested or any(p > document_pages for p in requested)
            or headers[0].get("scope") != scope
            or type(done[0].get("pages")) is not int or done[0].get("pages") != expected
            ):
        raise PDFExtractionError("pdf_worker_failed")
    if len(page_rows) != expected or [p.get("page") for p in page_rows] != requested:
        raise PDFExtractionError("pdf_worker_failed")
    metadata = headers[0].get("screening_metadata")
    if not isinstance(metadata, str) or len(metadata.encode()) > MAX_TEXT:
        raise PDFExtractionError("pdf_worker_failed")
    visible, screening, receipts = [], [metadata], []
    low = unresolved = same_page_native_matches = 0
    total_pixels = total_text = 0
    empty = []
    for page in page_rows:
        if type(page.get("page")) is not int:
            raise PDFExtractionError("pdf_worker_failed")
        pixels = page.get("pixels")
        if type(pixels) is not int or not 1 <= pixels <= 20_000_000:
            raise PDFExtractionError("pdf_worker_failed")
        total_pixels += pixels
        if total_pixels > 300_000_000:
            raise PDFExtractionError("pdf_capacity_limit")
        native, ocr, regions = page.get("native"), page.get("ocr"), page.get("ocr_regions")
        if not isinstance(native, str) or not isinstance(ocr, str) or not isinstance(regions, list):
            raise PDFExtractionError("pdf_worker_failed")
        annotations = page.get("annotations")
        if not isinstance(annotations, list) or len(annotations) > 10000 or any(not isinstance(a, dict) or any(k not in {"type", "contents", "value"} or not isinstance(v, str) or len(v.encode()) > MAX_TEXT for k, v in a.items()) for a in annotations):
            raise PDFExtractionError("pdf_worker_failed")
        if len(regions) > 100000:
            raise PDFExtractionError("pdf_capacity_limit")
        native_normal = " " + _normal(native) + " "
        low_page = unresolved_page = 0
        for region in regions:
            if not isinstance(region, dict) or not isinstance(region.get("text"), str) or isinstance(region.get("confidence"), bool) or not isinstance(region.get("confidence"), (int, float)) or not math.isfinite(region["confidence"]) or not 0 <= region["confidence"] <= 1:
                raise PDFExtractionError("pdf_worker_failed")
            box = region.get("box")
            if not isinstance(box, list) or len(box) != 4 or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 1 for v in box) or box[2] <= 0 or box[3] <= 0 or box[0]+box[2] > 1.000001 or box[1]+box[3] > 1.000001:
                raise PDFExtractionError("pdf_worker_failed")
            if region["confidence"] < .5:
                low_page += 1
                normalized = _normal(region["text"])
                # Same-page matches are diagnostic, not spatial confirmation.
                if len(normalized) >= 8 and " " + normalized + " " in native_normal:
                    same_page_native_matches += 1
                unresolved_page += 1
        if ocr != "\n".join(region["text"] for region in regions):
            raise PDFExtractionError("pdf_worker_failed")
        total_text += len(native.encode()) + len(ocr.encode())
        if total_text > MAX_TEXT:
            raise PDFExtractionError("pdf_capacity_limit")
        if not ocr.strip():
            empty.append(page["page"])
        low += low_page; unresolved += unresolved_page
        visible.append(f"[Page {page['page']}]\n{native}\n[Rendered-page OCR]\n{ocr}")
        screening.extend([native, ocr, json.dumps(page.get("annotations", []), ensure_ascii=False)])
        receipts.append({"page": page["page"], "native_sha256": _digest(native.encode()), "ocr_sha256": _digest(ocr.encode()), "native_bytes": len(native.encode()), "ocr_bytes": len(ocr.encode()), "ocr_regions": len(regions), "low_confidence_regions": low_page, "unresolved_low_confidence_regions": unresolved_page, "rendered_pixels": page.get("pixels")})
    if type(done[0].get("pixels")) is not int or done[0]["pixels"] != total_pixels or type(done[0].get("text_bytes")) is not int or done[0]["text_bytes"] != total_text:
        raise PDFExtractionError("pdf_worker_failed")
    visible_text, screening_text = "\n\n".join(visible), "\n\n".join(screening)
    if len(screening_text.encode()) > MAX_SCREENING or len(visible_text.encode()) > MAX_TEXT:
        raise PDFExtractionError("pdf_capacity_limit")
    return {"visible_text": visible_text, "screening_text": screening_text,
            "coverage": {"complete": False, "extraction_complete": True, "release_eligible": not empty and unresolved == 0, "pages_expected": expected, "pages_processed": len(page_rows), "document_pages": document_pages, "page_numbers": selected, "scope": scope, "unselected_pages_omitted": document_pages - expected, "low_confidence_regions": low, "unresolved_low_confidence_regions": unresolved, "resolved_low_confidence_regions": low - unresolved, "low_confidence_resolution_rule": "no-unverified-spatial-resolution-v1", "same_page_native_matches_diagnostic": same_page_native_matches, "empty_ocr_pages": empty, "empty_ocr_page_count": len(empty), "metadata_scanned": True, "limitations": ["OCR and native extraction do not prove perfect transcription or comprehension of diagrams.", "All low-confidence regions remain unresolved without verified spatial agreement; same-page native matches are diagnostic only.", "Memory receipt covers the worker, not system Vision helper services."] + (["Only selected pages are included; unselected pages are not approved or released."] if pages is not None else [])},
            "receipt": {"profile": PROFILE, "document_sha256": _digest(body), "worker_source_sha256": manifest.get("source_sha256"), "worker_sha256": manifest.get("worker_sha256"), "worker_identity": manifest.get("identity"), **metrics, "pages": receipts, "metadata_sha256": _digest(metadata.encode()), "metadata_bytes": len(metadata.encode()), "network_access": False, "document_pages": document_pages, "page_numbers": selected, "scope": scope, "whole_document_preflight": True}}


def extract_pdf(body: bytes, *, timeout_seconds: float, max_bytes: int, cancelled=None, pages=None) -> dict:
    """Extract locally; caller must screen *all* screening_text before release."""
    if type(body) is not bytes or type(max_bytes) is not int or not 1 <= max_bytes <= MAX_INPUT:
        raise PDFExtractionError("pdf_invalid_input")
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or not math.isfinite(timeout_seconds) or not .1 <= timeout_seconds <= 180:
        raise PDFExtractionError("pdf_invalid_input")
    if pages is not None and (type(pages) is not list or not pages or len(pages) > 150 or any(type(p) is not int or not 1 <= p <= 150 for p in pages) or pages != sorted(set(pages))):
        raise PDFExtractionError("pdf_invalid_pages")
    pages = list(pages) if pages is not None else None
    if cancelled is not None and not callable(cancelled):
        raise PDFExtractionError("pdf_invalid_input")
    if len(body) > max_bytes or not body:
        raise PDFExtractionError("pdf_capacity_limit")
    if not body.startswith(b"%PDF-") or b"%%EOF" not in body[-1024:]:
        raise PDFExtractionError("pdf_unreadable")
    if cancelled is not None and cancelled():
        raise PDFExtractionError("pdf_cancelled")
    deadline = time.monotonic() + timeout_seconds
    executable, manifest = _worker(cancelled, deadline)
    with _execution_slot(deadline, cancelled):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise PDFExtractionError("pdf_timeout")
        rows, metrics = _run(executable, body, remaining, cancelled, pages)
    try:
        return _assemble(rows, manifest, metrics, body, pages)
    except (KeyError, TypeError, IndexError):
        raise PDFExtractionError("pdf_worker_failed") from None
