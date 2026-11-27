"""Exercise batch add/collapse controls against the actual local UI script."""
from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which("node"), "Node is required for the batch DOM contract")
class BatchUsabilityTests(unittest.TestCase):
    def test_forms_details_and_poll_preservation(self):
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run([shutil.which("node"), str(root / "tests/batch_usability_contract.cjs")],
                                cwd=root, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
