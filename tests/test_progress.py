import concurrent.futures
import unittest
from unittest.mock import patch
from v3 import progress

class ProgressTests(unittest.TestCase):
    def setUp(self):
        with progress._LOCK: progress._RECORDS.clear()
    def test_unknown_then_actual_counts(self):
        self.assertIsNone(progress.begin('a')['percent'])
        with progress.track('a'):
            progress.publish('Routing', 'Astra', 'started', 0)
            self.assertIsNone(progress.get('a')['total_steps'])
            progress.publish('Specialists','Astra','completed',2,5)
        p=progress.get('a'); self.assertEqual(p['percent'],40)
        progress.update('a',completed_steps=1,total_steps=2)
        self.assertEqual(progress.get('a')['completed_steps'],2)
        self.assertEqual(progress.get('a')['percent'],99)
        self.assertEqual(progress.finish('a')['percent'],100)
        self.assertEqual(progress.get('a')['total_steps'],2)
    def test_context_restored_and_threads_isolated(self):
        progress.begin('outer');progress.begin('inner')
        with progress.track('outer'):
            with progress.track('inner'): progress.publish('Inner', completed_steps=1)
            progress.publish('Outer', completed_steps=2)
        self.assertIsNone(progress.publish('Outside', completed_steps=10))
        self.assertEqual(progress.get('inner')['completed_steps'],1)
        self.assertEqual(progress.get('outer')['completed_steps'],2)
        def work(i):
            key=f'thread-{i}'; progress.begin(key)
            with progress.track(key):
                for n in range(10): progress.publish('Step',completed_steps=n)
            return progress.finish(key)
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            self.assertTrue(all(x['completed_steps']==9 for x in pool.map(work,range(20))))
    def test_elapsed_freezes_no_sensitive_fields(self):
        with patch.object(progress.time,'monotonic',return_value=10): progress.begin('a')
        with patch.object(progress.time,'monotonic',return_value=13.5): p=progress.finish('a',success=False)
        with patch.object(progress.time,'monotonic',return_value=40):
            self.assertEqual(progress.get('a')['elapsed_seconds'],3.5)
        self.assertEqual(set(p),{'progress_id','status','completed_steps','total_steps','current_stage','current_actor','elapsed_seconds','percent','stages'})
        self.assertIsNone(p['percent'])
    def test_expiry_bound_validation(self):
        with patch.object(progress.time,'monotonic',return_value=10): progress.begin('a');progress.finish('a')
        with patch.object(progress.time,'monotonic',return_value=10+progress._FINISHED_TTL+1): self.assertIsNone(progress.get('a'))
        with patch.object(progress,'_MAX_RECORDS',2):
            progress.begin('b');progress.begin('c');progress.begin('d');self.assertIsNone(progress.get('b'))
        for bad in ['a/b','', 'x'*129]:
            with self.assertRaises(ValueError):progress.begin(bad)
        with self.assertRaises(ValueError):progress.update('c',completed_steps=True)
        self.assertIsNone(progress.get('unknown'))
if __name__=='__main__':unittest.main(verbosity=2)
