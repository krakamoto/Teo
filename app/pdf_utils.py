import re
import subprocess
from pathlib import Path


def get_pdf_page_count(path: str) -> int | None:
    """Return total page count of a PDF using pdfinfo, or None if unavailable."""
    pdf_path = Path(path).expanduser()
    if not pdf_path.is_file():
        return None
    try:
        res = subprocess.run(
            ["pdfinfo", str(pdf_path)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if res.returncode != 0:
            return None
        match = re.search(r"^Pages:\s+(\d+)", res.stdout, re.MULTILINE)
        return int(match.group(1)) if match else None
    except Exception:
        return None


def extract_pdf_text(
    path: str,
    page_start: int | None = None,
    page_end: int | None = None,
    max_chars: int = 55000,
) -> str:
    """Extract text from a PDF file (optionally bounded by page range) via pdftotext."""
    pdf_path = Path(path).expanduser()
    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF non trovato: {pdf_path}")

    cmd = ["pdftotext"]
    if page_start is not None and page_start >= 1:
        cmd.extend(["-f", str(page_start)])
    if page_end is not None and page_end >= 1:
        cmd.extend(["-l", str(page_end)])
    cmd.extend([str(pdf_path), "-"])

    res = subprocess.run(
        cmd,
        capture_output=True,
        timeout=45,
        check=False,
    )
    if res.returncode != 0:
        err = res.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Errore pdftotext su {pdf_path.name}: {err or res.returncode}")

    text = res.stdout.decode("utf-8", errors="replace")
    # Collapse excessive blank lines while preserving paragraph structure
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > max_chars:
        text = text[:max_chars] + "\n\n[... testo troncato per limite di contesto; restringi l'intervallo di pagine per una lettura integrale ...]"
    return text
