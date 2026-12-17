"""Saved learning and execution plans must not silently switch on reload."""
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]

class StudyResumeSelectionUITests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node required for saved-plan UI checks')
    def test_saved_learning_selection_and_bound_execution_resume(self):
        result = subprocess.run([shutil.which('node'), 'tests/study_resume_selection_ui_contract.cjs'],
                                cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
