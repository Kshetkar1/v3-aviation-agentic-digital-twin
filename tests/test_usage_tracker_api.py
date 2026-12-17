import json
import threading
import unittest
from unittest.mock import patch
from urllib.request import urlopen
from urllib.error import HTTPError
import server


class UsageAPI(unittest.TestCase):
    def setUp(self):
        self.http = server.make_server(0)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start(); self.addCleanup(self.close)
        self.base = 'http://127.0.0.1:' + str(self.http.server_port)

    def close(self):
        self.http.shutdown(); self.http.server_close(); self.thread.join(3)

    def get(self, path):
        try:
            with urlopen(self.base+path) as r: return r.status, json.load(r)
        except HTTPError as e: return e.code, json.load(e)

    def test_usage_projection_and_scan_are_read_only(self):
        with patch('v3.usage_tracker.load_usage_runs', return_value={'runs': [], 'scan': {'files_read': 0}}), \
             patch('v3.usage_tracker.usage_report', return_value={'schema_version': 1, 'calls': []}) as read:
            code, value = self.get('/api/usage-tracker')
        self.assertEqual(code, 200); self.assertEqual(value['attribution_scan'], {'files_read': 0})
        read.assert_called_once()

    def test_failures_do_not_echo_private_exception(self):
        with patch('v3.usage_tracker.load_usage_runs', side_effect=RuntimeError('private-secret')):
            code, value = self.get('/api/usage-tracker')
        self.assertEqual(code, 503); self.assertNotIn('private-secret', str(value))
        with patch('v3.session_usage.session_usage', side_effect=RuntimeError('private-secret')):
            code, value = self.get('/api/session-usage')
        self.assertEqual(code, 503); self.assertNotIn('private-secret', str(value))
