"""Study setup uses only metadata and never starts the experiment."""
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class StudySetupMarkupTests(unittest.TestCase):
    def test_real_setup_is_separate_from_demo_and_has_accessible_controls(self):
        html = (ROOT / 'web/index.html').read_text()
        self.assertEqual(html.count('id="study-setup"'), 1)
        self.assertLess(html.index('id="research-real-view"'), html.index('id="study-setup"'))
        self.assertIn('src="/study-setup.js" defer', html)
        self.assertIn('id="research-mode-real" class="secondary-button active" type="button" aria-pressed="true"', html)
        self.assertIn('<div id="research-synthetic-view" hidden>', html)
        research = (ROOT / 'web/research.js').read_text()
        self.assertIn('const real = {mode:"real"', research)
        self.assertIn('function load(experiment) { setResearchMode("synthetic")', research)
        self.assertIn('id="study-setup-form"', html)
        for field in ('study-title', 'study-task', 'study-dataset', 'study-question', 'study-horizon-kind', 'study-horizon-description', 'study-horizon-value', 'study-horizon-unit', 'study-saved'):
            self.assertIn('for="' + field + '"', html)
        self.assertIn('id="study-start" class="secondary-button" type="button" disabled', html)
        self.assertIn('Save study setup', html)
        self.assertIn('Full study execution checks its source, model, and budget requirements before starting.', html)
        css = (ROOT / 'web/style.css').read_text()
        self.assertIn('.study-form-grid,.study-team-grid,.study-horizon-grid{grid-template-columns:minmax(0,1fr)}', css)

    @unittest.skipUnless(shutil.which('node'), 'Node is required for the browser-controller check')
    def test_study_setup_behavior(self):
        result = subprocess.run([shutil.which('node'), 'tests/study_setup_ui_contract.cjs'], cwd=ROOT,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
