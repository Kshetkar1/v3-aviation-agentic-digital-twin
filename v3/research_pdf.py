"""Render saved research reports as local, self-contained PDFs.

Runtime setup on this Apple-Silicon workspace (no global installation):
    /opt/homebrew/bin/python3.11 -m pip install --target runtime/report_dependencies \
        'weasyprint==70.0' 'pypdf==7.2.0'

The server can run under x86 Anaconda, but Homebrew's Pango/GObject libraries
are arm64. Rendering therefore occurs in the existing arm64 Python when the
isolated dependency directory is present. Environment changes apply only to
that subprocess. No model/provider calls or network assets are used.
"""
import os
from pathlib import Path
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
DEPENDENCIES = ROOT / "runtime/report_dependencies"
PARTS = {"p1", "p2", "p3", "p4", "combined"}


class PDFRenderError(ValueError):
    pass


PRINT_CSS = """
@page {
  size: A4;
  margin: 16mm 15mm 18mm;
  @top-left { content: "Kanu Shetkar | CE 3890/5999"; font-family: sans-serif;
              font-size: 8pt; color: #52635b; }
  @bottom-left { content: "Synthetic research demonstration - review draft";
                 font-family: sans-serif; font-size: 7pt; color: #52635b; }
  @bottom-right { content: "Page " counter(page) " of " counter(pages);
                  font-family: sans-serif; font-size: 8pt; color: #52635b; }
}
@media print {
  html, body { margin: 0; padding: 0; max-width: none; }
  body { font-size: 9pt; line-height: 1.45; }
  body:after { content: none; }
  h1 { font-size: 21pt; line-height: 1.2; margin: 0 0 12pt; }
  h2 { font-size: 14pt; line-height: 1.25; margin-top: 21pt; break-after: avoid; }
  h3 { font-size: 11pt; margin-top: 15pt; break-after: avoid; }
  p { orphans: 3; widows: 3; }
  .banner { padding: 10pt; font-size: 9pt; }
  .small { font-size: 7pt; overflow-wrap: anywhere; }
  table { font-size: 7.4pt; line-height: 1.3; table-layout: fixed;
          break-inside: auto; width: 100%; margin: 10pt 0; }
  th, td { padding: 5pt; overflow-wrap: anywhere; vertical-align: top; }
  thead { display: table-header-group; }
  tr { break-inside: avoid; }
  .equation { padding: 10pt; font-size: 8pt; line-height: 1.5;
              white-space: normal; overflow-wrap: anywhere; break-inside: avoid; }
  pre { font-size: 7pt; line-height: 1.25; padding: 8pt; white-space: pre-wrap;
        overflow-wrap: anywhere; break-inside: auto; }
  svg { max-height: 175mm; width: 100%; height: auto; break-inside: avoid;
        margin: 9pt 0; }
}
"""


_RENDER_SCRIPT = r'''
import sys
from weasyprint import HTML
try:
    from weasyprint.urls import URLFetcher
    local_only = URLFetcher(allowed_protocols={"data"}, fail_on_errors=True)
except ImportError:
    from weasyprint import default_url_fetcher
    def local_only(url, *args, **kwargs):
        if not url.startswith("data:"):
            raise ValueError("PDF renderer only permits embedded data assets.")
        return default_url_fetcher(url, *args, **kwargs)

source = sys.stdin.buffer.read().decode("utf-8")
document = HTML(string=source, url_fetcher=local_only)
sys.stdout.buffer.write(document.write_pdf())
'''


def _render_environment():
    """Select a compatible interpreter and isolate dependency lookup."""
    env = os.environ.copy()
    homebrew = Path("/opt/homebrew/bin/python3.11")
    if homebrew.exists() and (DEPENDENCIES / "weasyprint").is_dir():
        python = str(homebrew)
        env["PYTHONPATH"] = str(DEPENDENCIES)
        env["DYLD_FALLBACK_LIBRARY_PATH"] = "/opt/homebrew/lib"
    else:
        python = sys.executable
        if (DEPENDENCIES / "weasyprint").is_dir():
            env["PYTHONPATH"] = str(DEPENDENCIES)
    # Prevent interpreter bytecode side effects in the source tree.
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return python, env


def render_pdf(experiment, part="combined"):
    """Return PDF bytes for a saved experiment without modifying its record."""
    if part not in PARTS:
        raise PDFRenderError("Choose p1, p2, p3, p4 or combined.")
    if not isinstance(experiment, dict):
        raise PDFRenderError("A saved experiment object is required.")
    from .research_reports import render_report
    source = render_report(experiment, part)
    # The report's mathematical Unicode subscripts are not all present in the
    # bundled text face. Spell equation variables in unambiguous ASCII rather
    # than letting a PDF viewer display missing-glyph boxes. HTML stays editable.
    math_symbols = {"μ": "mu", "σ": "sigma", "ε": "epsilon", "Σ": "SUM", "∑": "SUM", "∏": "PRODUCT",
                    "ₛ": "_s", "ₗ": "_l", "₀": "_0", "ₕ": "_h", "ᵢ": "_i", "ⱼ": "_j", "ₖ": "_k",
                    "²": "^2", "−": "-", "∼": "~", "→": " -> ", "∈": " in "}
    def safe_equation(match):
        text = match.group(0)
        for symbol, replacement in math_symbols.items():
            text = text.replace(symbol, replacement)
        return text
    source = re.sub(r"<div class=['\"]equation['\"]>.*?</div>", safe_equation, source, flags=re.S)
    source = source.replace("</head>", "<style>" + PRINT_CSS + "</style></head>")
    data = source.encode("utf-8")
    if len(data) > 8_000_000:
        raise PDFRenderError("The report exceeds the PDF rendering capacity.")
    python, environment = _render_environment()
    try:
        result = subprocess.run([python, "-c", _RENDER_SCRIPT], input=data,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                timeout=60, cwd=str(ROOT), env=environment)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PDFRenderError("The local PDF renderer could not finish. Check the isolated dependencies documented in v3/research_pdf.py.") from error
    if result.returncode != 0 or not result.stdout.startswith(b"%PDF-"):
        raise PDFRenderError("The local PDF renderer failed. Install the compatible isolated dependencies documented in v3/research_pdf.py; no replacement report was generated.")
    return result.stdout
