from pathlib import Path
import shutil
import subprocess
import unittest

class StudyPrognosisUITests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node required')
    def test_explicit_forecast_review_and_uncertain_save_recovery(self):
        result=subprocess.run([shutil.which('node'),'tests/study_prognosis_ui_contract.cjs'],
            cwd=Path(__file__).resolve().parents[1],capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
