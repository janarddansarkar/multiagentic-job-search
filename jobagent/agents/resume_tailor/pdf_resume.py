"""PDF-as-is mode: no tailoring. Every job gets the PDF you uploaded, unchanged.

Used when there is no LaTeX master (resume/resume_1page.tex) but resume/uploaded_resume.pdf exists.
Same interface as the tailor's output, so the scorer, approval email and Applier need no changes.
"""
from pathlib import Path


class PdfResume:
    def __init__(self, pdf_path):
        self.pdf = Path(pdf_path)

    def tailor(self, job: dict, parsed: dict) -> dict:
        if not self.pdf.exists():
            raise FileNotFoundError(f"missing resume PDF: {self.pdf}")
        return {"base": "your uploaded PDF (not tailored)", "pdf_path": str(self.pdf), "diff_path": None,
                "claims": [], "dropped": []}
