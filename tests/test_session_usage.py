import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from v3.session_usage import session_usage, _counts


class SessionUsageTests(unittest.TestCase):
    def test_missing_counts_and_optional_counts_are_not_zero(self):
        self.assertIsNone(_counts({}))
        result = _counts({'input_tokens': 10, 'output_tokens': 2, 'total_tokens': 12})
        self.assertIsNone(result['cached_input_tokens'])
        self.assertIsNone(result['reasoning_output_tokens'])
    def test_numeric_only_dedup_and_subset_accounting(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve(); (root/'usage_tracker').mkdir()
            log = root/'session.jsonl'
            def event(n):
                return {'type':'event_msg','timestamp':'2026-11-29','payload':{'type':'token_count',
                    'info':{'total_token_usage':{'input_tokens':n,'cached_input_tokens':n//2,
                            'output_tokens':10,'reasoning_output_tokens':5,'total_tokens':n+10}}}}
            log.write_text('\n'.join(json.dumps(x) for x in [
                {'type':'response_item','payload':{'text':'SECRET PRIVATE PROMPT'}},event(100),event(100),event(120)]))
            (root/'usage_tracker/session_sources.json').write_text(json.dumps({'sources':[{'path':str(log)}]}))
            result=session_usage(root,allowed_root=root)
            self.assertNotIn('SECRET',str(result)); self.assertNotIn(str(log),str(result))
            session=result['sessions'][0]
            self.assertEqual(session['cumulative_tokens']['total_tokens'],130)
            self.assertEqual(len(session['recent_intervals']),1)
            self.assertEqual(session['recent_intervals'][0]['tokens']['total_tokens'],20)
            self.assertIsNone(session['estimated_cost_usd'])

    def test_unselected_or_outside_logs_remain_unavailable(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp).resolve(); (root/'usage_tracker').mkdir()
            self.assertEqual(session_usage(root)['status'],'unavailable')
            (root/'usage_tracker/session_sources.json').write_text(json.dumps({'sources':[{'path':'/tmp/elsewhere'}]}))
            self.assertEqual(session_usage(root,allowed_root=root)['status'],'unavailable')
