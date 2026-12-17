from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]

class StudyExecutionUITests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node required for cohort selection checks')
    def test_approved_cohort_selection(self):
        result = subprocess.run([shutil.which('node'), 'tests/cohort_selection_ui_contract.cjs'], cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which('node'), 'Node required for screening coverage checks')
    def test_read_only_source_coverage(self):
        result = subprocess.run([shutil.which('node'), 'tests/source_coverage_ui_contract.cjs'], cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which('node'), 'Node required for source file draft checks')
    def test_source_configuration_file_load(self):
        result = subprocess.run([shutil.which('node'), 'tests/source_file_ui_contract.cjs'], cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which('node'), 'Node required for review import checks')
    def test_review_source_imports(self):
        result = subprocess.run([shutil.which('node'), 'tests/source_admin_ui_contract.cjs'], cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which('node'), 'Node required for persisted settings checks')
    def test_persisted_execution_settings(self):
        result = subprocess.run([shutil.which('node'), 'tests/study_settings_ui_contract.cjs'], cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which('node'), 'Node required for full-study UI contract checks')
    def test_explicit_gated_execution_and_recovery(self):
        result = subprocess.run([shutil.which('node'), 'tests/study_execution_ui_contract.cjs'], cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

if __name__ == '__main__':
    unittest.main()
