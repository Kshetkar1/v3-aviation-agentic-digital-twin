import json
from pathlib import Path
import tempfile
import unittest

from v3.real_cohort import digest
from v3.study_readiness import GATES, readiness


class StudyReadinessReasonTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'study_readiness'
        self.root.mkdir()
        self.study = {'study_id': 'a' * 32, 'config_sha256': 'b' * 64,
                      'dataset': {'counts': {'learning_reports': 2}}}

    def save_review(self, explanation):
        record = {'config_sha256': self.study['config_sha256'],
                  'gates': {key: {'ready': False, 'evidence': ''} for key in GATES}}
        record['gates']['models']['evidence'] = explanation
        record['record_sha256'] = digest(record)
        path = self.root / (self.study['study_id'] + '.json')
        path.write_text(json.dumps(record))
        return path

    def test_pending_review_shows_its_specific_blocker_without_unlocking(self):
        explanation = 'The cylinder model does not apply to the broad diagnosis study.'
        self.save_review(explanation)
        result = readiness(self.study, self.root)
        gate = next(g for g in result['gates'] if g['id'] == 'models')
        self.assertEqual(gate['reason'], explanation)
        self.assertFalse(gate['ready'])
        self.assertFalse(result['final_test_ready'])

    def test_changed_unsealed_reason_is_not_displayed_or_trusted(self):
        path = self.save_review('A genuine unresolved model review.')
        changed = json.loads(path.read_text())
        changed['gates']['models'] = {'ready': True, 'evidence': 'Forged approval'}
        path.write_text(json.dumps(changed))
        result = readiness(self.study, self.root)
        gate = next(g for g in result['gates'] if g['id'] == 'models')
        self.assertEqual(gate['reason'], GATES['models'])
        self.assertFalse(gate['ready'])
        self.assertFalse(result['final_test_ready'])


if __name__ == '__main__':
    unittest.main()
