"""Compile LaTeX resumes to PDF and diff a tailored resume against the master."""
import difflib
import shutil
import subprocess
from pathlib import Path


class CompileError(RuntimeError):
    pass


def _engine() -> str:
    for name in ("tectonic", "pdflatex"):
        if shutil.which(name):
            return name
    raise CompileError("No LaTeX engine found. Install tectonic (brew install tectonic) or a TeX distribution.")


def compile_latex(tex_path: str | Path, out_dir: str | Path | None = None) -> Path:
    tex = Path(tex_path).resolve()
    out = Path(out_dir).resolve() if out_dir else tex.parent
    out.mkdir(parents=True, exist_ok=True)
    engine = _engine()
    if engine == "tectonic":
        cmd = ["tectonic", "--outdir", str(out), str(tex)]
    else:
        cmd = ["pdflatex", "-interaction=nonstopmode", "-halt-on-error", f"-output-directory={out}", str(tex)]
    proc = subprocess.run(cmd, cwd=tex.parent, capture_output=True, text=True, timeout=120)
    pdf = out / (tex.stem + ".pdf")
    if proc.returncode != 0 or not pdf.exists():
        tail = (proc.stdout + proc.stderr)[-1500:]
        raise CompileError(f"{engine} failed for {tex.name}:\n{tail}")
    return pdf


def resume_diff(master_text: str, tailored_text: str, master_name="master.tex", tailored_name="tailored.tex") -> str:
    return "".join(difflib.unified_diff(
        master_text.splitlines(keepends=True), tailored_text.splitlines(keepends=True),
        fromfile=master_name, tofile=tailored_name, n=2))


def pdf_pages(pdf_path: str | Path) -> int | None:
    """Page count, or None if it cannot be determined (pypdf missing)."""
    try:
        from pypdf import PdfReader
    except ImportError:
        return None
    try:
        return len(PdfReader(str(pdf_path)).pages)
    except Exception:  # noqa: BLE001 - unreadable PDF: skip the page check rather than fail the job
        return None
