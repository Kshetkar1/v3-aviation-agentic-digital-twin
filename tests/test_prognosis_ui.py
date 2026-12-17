"""Browser contract for explicit, post-lock forecast evaluation; fixtures only."""
from pathlib import Path
import subprocess
import unittest

class PrognosisUITests(unittest.TestCase):
    def test_locked_outcome_evaluation_has_no_prediction_or_threshold_side_effect(self):
        root=Path(__file__).resolve().parents[1]
        result=subprocess.run(['node','tests/prognosis_ui_contract.cjs'],cwd=root,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
