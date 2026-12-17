from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]

class ModelWorkflowUITests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node required for source retrieval UI checks')
    def test_source_retrieval_context(self):
        result = subprocess.run([shutil.which('node'), 'tests/source_retrieval_ui_contract.cjs'], cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which('node'), 'Node required for model workflow UI checks')
    def test_explicit_model_workflow(self):
        result = subprocess.run([shutil.which('node'), 'tests/model_workflow_ui_contract.cjs'], cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

if __name__ == '__main__':
    unittest.main()
