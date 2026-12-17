from pathlib import Path
import shutil
import subprocess
import unittest

class LearningReuseUITests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node required')
    def test_explicit_link_and_execution_bypass_duplicate_learning(self):
        result=subprocess.run([shutil.which('node'),'tests/learning_reuse_ui_contract.cjs'],
          cwd=Path(__file__).resolve().parents[1],capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
