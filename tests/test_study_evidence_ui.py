from pathlib import Path
import shutil
import subprocess
import unittest
ROOT = Path(__file__).resolve().parents[1]

class StudyEvidenceUITests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node required for evidence binding UI')
    def test_explicit_reviewed_evidence_binding(self):
        result = subprocess.run([shutil.which('node'), 'tests/study_evidence_ui_contract.cjs'], cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which('node'), 'Node required for input disposition UI')
    def test_explicit_unavailable_input_review(self):
        result = subprocess.run([shutil.which('node'), 'tests/study_dispositions_ui_contract.cjs'], cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

if __name__ == '__main__':
    unittest.main()
