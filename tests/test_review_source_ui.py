from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]

class ReviewSourceUITests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node required for source-review UI checks')
    def test_explicit_original_fields_and_legacy_span_review(self):
        result = subprocess.run([shutil.which('node'), 'tests/review_source_ui_contract.cjs'], cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

if __name__ == '__main__':
    unittest.main()
