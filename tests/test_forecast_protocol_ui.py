from pathlib import Path
import shutil
import subprocess
import unittest

class ForecastProtocolUITests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node required')
    def test_explicit_protocol_selection_does_not_call_provider(self):
        r=subprocess.run([shutil.which('node'),'tests/forecast_protocol_ui_contract.cjs'],cwd=Path(__file__).resolve().parents[1],capture_output=True,text=True,timeout=20)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr)
