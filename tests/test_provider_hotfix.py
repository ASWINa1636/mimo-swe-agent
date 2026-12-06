"""Offline regression tests for bounded transport and fallback observability."""
import json
import subprocess
import unittest
from unittest.mock import patch
from agent.provider_manager import request_json, TransportError
from test_real_agent import CloudTests


class TransportTests(unittest.TestCase):
    @patch('agent.provider_manager.subprocess.run')
    def test_wall_clock_timeout(self, run):
        run.side_effect = subprocess.TimeoutExpired(['python'], 0.5)
        with self.assertRaisesRegex(TransportError, 'wall_clock_timeout'):
            request_json('https://example.invalid', 'secret', {}, 0.5)
        self.assertEqual(run.call_args.kwargs['timeout'], 0.5)
        self.assertNotIn('secret', str(run.call_args.args))

    @patch('agent.provider_manager.subprocess.run')
    def test_success_envelope(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, json.dumps({'ok':True,'data':{'answer':1}}), '')
        self.assertEqual(request_json('https://example.invalid', 'secret', {}, 1), {'answer':1})

    @patch('agent.provider_manager.subprocess.run')
    def test_http_error_preserved(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, json.dumps({'ok':False,'reason':'http_429','status':429,'retry_after':'30'}), '')
        with self.assertRaises(TransportError) as caught:
            request_json('https://example.invalid', 'secret', {}, 1)
        self.assertEqual(caught.exception.status, 429)
        self.assertEqual(caught.exception.retry_after, '30')

    @patch('agent.provider_manager.subprocess.run')
    def test_worker_invalid_output(self, run):
        run.return_value = subprocess.CompletedProcess([], 1, 'not json', 'private data')
        with self.assertRaisesRegex(TransportError, 'transport_worker_invalid_response'):
            request_json('https://example.invalid', 'secret', {}, 1)

    def test_worker_entrypoint(self):
        # No network access: invalid input is rejected inside a real child process.
        from agent.provider_manager import ROOT
        import sys
        r = subprocess.run([sys.executable,'-m','agent.provider_manager','--http-worker'],
                           cwd=ROOT,input='{}',encoding='utf-8',capture_output=True,timeout=5,check=True)
        self.assertEqual(json.loads(r.stdout), {'ok':False,'reason':'transport_worker_error'})


class FallbackTests(CloudTests):
    def test_failed_fallback_is_recorded(self):
        from agent.provider_manager import ProviderUnavailable
        llm = self.adapter(error=TransportError('wall_clock_timeout'))
        llm.begin_attempt(1)
        llm.history.append([llm.clock(),llm.rate_limiter.tpm])
        with self.assertRaisesRegex(ProviderUnavailable,'minute_budget'):
            llm.generate('fix',max_tokens=512)
        self.assertEqual(llm.events[-1]['provider'],'groq')
        self.assertEqual(llm.events[-1]['status'],'unavailable')
        self.assertIn('minute_budget',llm.events[-1]['reason'])
