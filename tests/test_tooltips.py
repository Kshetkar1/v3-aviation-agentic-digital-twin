"""Exercise the actual tooltip module with an isolated, deterministic DOM."""
from pathlib import Path
import shutil
import subprocess
import unittest


@unittest.skipUnless(shutil.which("node"), "Node.js is required for the tooltip UI contract")
class TooltipContractTests(unittest.TestCase):
    def test_accessibility_dismissal_and_viewport_placement(self):
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [shutil.which("node"), str(root / "tests" / "tooltip_contract.cjs")],
            cwd=root, capture_output=True, text=True, timeout=20, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
