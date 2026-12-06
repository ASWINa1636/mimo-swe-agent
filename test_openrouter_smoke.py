import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from evaluation.openrouter_smoke import free_models, generate, DEFAULT, Quota


class SmokeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.q = Quota(Path(self.tmp.name) / 'quota.sqlite3', daily=1)

    def test_catalog_filters_paid_and_missing_prices(self):
        self.assertEqual(free_models({'data': [
            {'id': DEFAULT, 'pricing': {'prompt': '0', 'completion': '0'}},
            {'id': 'other:free', 'pricing': {'prompt': '0', 'completion': '1'}},
            {'id': 'paid', 'pricing': {'prompt': '0', 'completion': '0'}},
            {'id': 'unknown:free', 'pricing': {}}]}), [DEFAULT])

    @patch('evaluation.openrouter_smoke.request_json')
    def test_success_and_shared_quota(self, call):
        call.return_value = {'model': DEFAULT, 'choices': [{'finish_reason':'stop', 'message':{'content':'def f(): return 1'}}]}
        self.assertEqual(generate(DEFAULT, 'test', 'fake', self.q, 30)[1]['status'], 'generated')
        self.assertEqual(generate(DEFAULT, 'test', 'fake', self.q, 30)[1]['reason'], 'daily_cap')
        self.assertEqual(call.call_count, 1)
        self.assertEqual(call.call_args.args[2]['provider']['max_price']['completion'], 0)

    @patch('evaluation.openrouter_smoke.request_json')
    def test_unavailable_no_retry(self, call):
        call.side_effect = HTTPError('https://openrouter.ai', 404, 'not found', {}, None)
        self.assertEqual(generate(DEFAULT, 'test', 'fake', self.q, 30)[1]['reason'], 'http_404')
        self.assertEqual(self.q.used(), 1)
        self.assertEqual(call.call_count, 1)

    @patch('evaluation.openrouter_smoke.request_json')
    def test_429_no_retry(self, call):
        call.side_effect = HTTPError('https://openrouter.ai', 429, 'rate limited', {'Retry-After':'300'}, None)
        self.assertEqual(generate(DEFAULT, 'test', 'fake', self.q, 30)[1]['retry_after'], '300')
        self.assertEqual(call.call_count, 1)

    @patch('evaluation.openrouter_smoke.request_json')
    def test_truncated(self, call):
        call.return_value = {'choices':[{'finish_reason':'length', 'message':{'content':'def f()'}}]}
        self.assertIsNone(generate(DEFAULT, 'test', 'fake', self.q, 30)[0])

if __name__ == '__main__':
    unittest.main()
