"""Local PDF export boundaries and actual rendered content checks."""
import copy
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from v3.research_pdf import PDFRenderError, render_pdf, _render_environment


class PDFExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from v3.research import ResearchStore
        cls.temp = tempfile.TemporaryDirectory()
        cls.store = ResearchStore(root=Path(cls.temp.name))
        cls.experiment = cls.store.run_demo()

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_actual_pdf_contains_saved_results_and_labels(self):
        from pypdf import PdfReader
        original = copy.deepcopy(self.experiment)
        pdf = render_pdf(self.experiment, "p4")
        self.assertTrue(pdf.startswith(b"%PDF-"))
        reader = PdfReader(BytesIO(pdf))
        text = "\n".join(page.extract_text() for page in reader.pages)
        self.assertIn("INVENTED DEMONSTRATION", text)
        self.assertIn("ExpectedLoss", text)
        self.assertIn("detailed P4 handout remains unverified", text)
        self.assertIn("Kanu Shetkar", text)
        self.assertGreater(len(reader.pages), 1)
        self.assertEqual(self.experiment, original)

    def test_bad_part_and_renderer_failure_do_not_fabricate_a_pdf(self):
        with self.assertRaises(PDFRenderError):
            render_pdf(self.experiment, "unknown")
        with patch("v3.research_pdf.subprocess.run", side_effect=OSError("unavailable")):
            with self.assertRaises(PDFRenderError):
                render_pdf(self.experiment, "p1")

    def test_environment_changes_are_local_to_subprocess(self):
        import os
        original = dict(os.environ)
        python, environment = _render_environment()
        self.assertTrue(python)
        self.assertEqual(environment["PYTHONDONTWRITEBYTECODE"], "1")
        self.assertEqual(dict(os.environ), original)


if __name__ == "__main__":
    unittest.main()
