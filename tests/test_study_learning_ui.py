"""Real learning controls stay explicit, bounded and separate from evaluation."""
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


class StudyLearningUITests(unittest.TestCase):
    def test_learning_controls_are_accessible_and_distinguish_training(self):
        html = (ROOT / 'web/index.html').read_text()
        self.assertEqual(html.count('id="study-learning"'), 1)
        self.assertIn('src="/study-learning.js" defer', html)
        self.assertIn('for="study-learning-select"', html)
        self.assertIn('for="study-learning-count"', html)
        self.assertIn('Test cases and their answers do not enter this learning plan.', html)
        self.assertIn('incurs API charges', html)
        self.assertIn('id="study-learning-stop"', html)
        self.assertIn('role="status" aria-live="polite"', html)
        self.assertIn('cumulative source-backed lessons', html)
        self.assertIn('Full study execution checks its source, model, and budget requirements before starting.', html)

    @unittest.skipUnless(shutil.which('node'), 'Node is required for learning UI behavior checks')
    def test_learning_behavior(self):
        result = subprocess.run([shutil.which('node'), 'tests/study_learning_ui_contract.cjs'], cwd=ROOT,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which('node'), 'Node is required for replay UI checks')
    def test_one_click_replay(self):
        result = subprocess.run([shutil.which('node'), 'tests/study_replay_ui_contract.cjs'], cwd=ROOT,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_replay_is_primary_and_settings_are_optional(self):
        html = (ROOT / 'web/index.html').read_text()
        self.assertLess(html.index('id="study-learning"'), html.index('id="study-setup"'))
        self.assertIn('<details id="study-settings"><summary>Study settings and saved setups</summary>', html)
        self.assertIn('id="study-replay-start"', html)
        self.assertIn('historical replay, not a live data feed', html)


if __name__ == '__main__':
    unittest.main()
