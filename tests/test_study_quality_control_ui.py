from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]

class StudyQualityControlUITests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node required for QC UI contract')
    def test_blinded_explicit_quality_control_workflow(self):
        result = subprocess.run([shutil.which('node'), 'tests/study_quality_control_ui_contract.cjs'],
                                cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which('node'), 'Node required for forecast QC UI contract')
    def test_forecast_blinded_quality_control_workflow(self):
        result = subprocess.run([shutil.which('node'), 'tests/study_quality_control_ui_contract.cjs', '--forecast'],
                                cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

if __name__ == '__main__':
    unittest.main()
