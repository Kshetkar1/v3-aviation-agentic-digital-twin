"""Browser contract for optional early-question commitment provenance."""
from pathlib import Path
import shutil
import subprocess
import unittest


class ForecastReviewBindingUITests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node required')
    def test_linked_import_preserves_binding_without_auto_approval_or_execution(self):
        result = subprocess.run([shutil.which('node'), 'tests/forecast_review_binding_ui_contract.cjs'],
            cwd=Path(__file__).resolve().parents[1],capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
