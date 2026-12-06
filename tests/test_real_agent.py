"""Offline tests. No API keys, network, Docker or model packages required."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from agent.quota_manager import Quota
from agent.provider_manager import CloudLLM, ProviderUnavailable, TransportError, NVIDIA, DEFAULT_MODELS, select_free_models
from integration.real_repository import snapshot, protected_path, verify_command
from real_agent import run_task


def model(mid, price='0'):
    return {'id':mid,'pricing':{'prompt':price,'completion':'0'},
            'architecture':{'input_modalities':['text'],'output_modalities':['text']}}


def completion(mid):
    return {'model':mid,'choices':[{'finish_reason':'stop','message':{'content':'[]'}}],
            'usage':{'prompt_tokens':100,'completion_tokens':20,'cost':0}}


class CloudTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        env=patch.dict(os.environ,{'OPENROUTER_API_KEY':'fake','GROQ_API_KEY':'fake',
             'OPENROUTER_MODEL':NVIDIA,'OPENROUTER_FALLBACK_MODELS':DEFAULT_MODELS[1],
             'GROQ_TPM':'8000','GROQ_SAFETY_RATIO':'0.90'},clear=True)
        env.start(); self.addCleanup(env.stop)
        self.q=Quota(Path(self.temp.name)/'quota.sqlite3')
        self.calls=[]

    def adapter(self, rows=None, error=None, groq_error=None):
        rows=[model(NVIDIA)] if rows is None else rows
        def send(url,key,payload,timeout):
            self.calls.append((url,payload,timeout))
            if payload is None: return {'data':rows}
            if 'openrouter' in url and error: raise error
            if 'groq' in url and groq_error: raise groq_error
            return completion(payload['model'])
        return CloudLLM(quota=self.q,transport=send,count=lambda x:len(x.split()))

    def test_primary_and_retry(self):
        llm=self.adapter(); llm.begin_attempt(1)
        self.assertEqual(llm.generate('fix',max_tokens=512),'[]')
        self.assertEqual(llm.model,NVIDIA)
        llm.begin_attempt(2); llm.generate('fix',max_tokens=512)
        self.assertEqual(llm.model,'openai/gpt-oss-120b')
        self.assertEqual(self.q.used(),1)
        self.assertEqual(llm.get_usage()['actual_reported_tokens'],240)
        self.assertEqual(self.calls[1][1]['provider']['max_price']['prompt'],0)

    def test_alternative_when_missing(self):
        llm=self.adapter([model(DEFAULT_MODELS[1])]); llm.begin_attempt(1)
        llm.generate('fix',max_tokens=512)
        self.assertEqual(llm.model,DEFAULT_MODELS[1])

    def test_paid_or_unknown_models_excluded(self):
        self.assertEqual(select_free_models([model(NVIDIA,'0.01'),model('unknown:free')],[NVIDIA]),[])
        llm=self.adapter([]); llm.begin_attempt(1); llm.generate('fix',max_tokens=512)
        self.assertEqual(self.q.used(),0)
        self.assertEqual(llm.provider,'groq')

    def test_429_switches_without_retry(self):
        llm=self.adapter(error=TransportError('http_429',429,'300'))
        llm.begin_attempt(1); llm.generate('fix',max_tokens=512); llm.generate('fix2',max_tokens=512)
        self.assertEqual(self.q.used(),1)
        self.assertEqual(sum(p is not None for _,p,_ in self.calls),3)
        self.assertTrue(llm.or_blocked)

    def test_both_unavailable(self):
        llm=self.adapter(error=TransportError('http_429',429),groq_error=TransportError('http_429',429))
        llm.begin_attempt(1)
        with self.assertRaises(ProviderUnavailable): llm.generate('fix',max_tokens=512)
        self.assertEqual(sum(p is not None for _,p,_ in self.calls),2)
        self.assertTrue(llm.groq_blocked)

    def test_daily_limit_persisted(self):
        for _ in range(50):
            # Space calls across three minute windows while preserving rolling day.
            now=100000+(_//20)*61
            self.assertIsNone(self.q.reserve(now))
        reopened=Quota(self.q.path)
        self.assertEqual(reopened.reserve(100200),'daily_cap')
        self.assertIsNone(reopened.reserve(186401))

    def test_minute_limit(self):
        for _ in range(20): self.assertIsNone(self.q.reserve(100000))
        self.assertEqual(self.q.reserve(100001),'minute_cap')
        self.assertIsNone(self.q.reserve(100061))

    def test_budget_does_not_send(self):
        llm=self.adapter(); llm.set_session_budget(1); llm.begin_attempt(1)
        with self.assertRaises(ProviderUnavailable): llm.generate('fix',max_tokens=512)
        self.assertEqual(self.q.used(),0)
        self.assertEqual(sum(p is not None for _,p,_ in self.calls),0)

    def test_groq_minute_cap_no_sleep(self):
        llm=self.adapter([]); llm.begin_attempt(2)
        llm.history.append([llm.clock(),llm.rate_limiter.tpm])
        with self.assertRaisesRegex(ProviderUnavailable,'minute_budget'): llm.generate('fix',max_tokens=512)
        self.assertEqual(self.calls,[])


class RepoTests(unittest.TestCase):
    def test_git_snapshot_and_dirty_rejection(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            def git(*a): subprocess.run(['git','-C',d,*a],check=True,capture_output=True)
            git('init'); (p/'source.py').write_text('x=1\n'); git('add','.'); git('-c','user.name=Test','-c','user.email=test@example.invalid','commit','-m','initial')
            head,archive=snapshot(p)
            self.assertEqual(len(head),40); self.assertGreater(len(archive),0)
            (p/'source.py').write_text('x=2\n')
            with self.assertRaisesRegex(ValueError,'clean HEAD'): snapshot(p)

    def test_protected_paths(self):
        for name in ['.env','tests/test_x.py','pytest.ini','package.json','src/conftest.py']:
            self.assertTrue(protected_path(name),name)
        self.assertFalse(protected_path('src/logic.py'))

    def test_exit_codes(self):
        for code,status in [(0,'passed'),(1,'failed'),(2,'infrastructure_error'),(124,'infrastructure_error')]:
            box=SimpleNamespace(execute=lambda command:{'exit_code':code,'output':'test'})
            self.assertEqual(verify_command(box,['pytest'],5)['status'],status)

    def test_real_task_fallback_and_checkpoint(self):
        # Fake container and agent isolate the orchestration from Docker.
        class FakeSandbox:
            def __enter__(self): return self
            def __exit__(self,*a): pass
            def apply_patch(self,patch): self.patch=patch
            def execute(self,cmd): return {'exit_code':0,'output':'source.py\0'}
        class FakeAgent:
            max_files=5
            def __init__(self,box,llm): self.llm=llm
            def select_files(self,*a): return ['source.py']
            def candidates(self,*a): return ['source.py']
            def solve(self,*a,**kw): return 'patch-'+str(self.llm.attempt)
        class FakeLLM:
            def begin_attempt(self,n): self.attempt=n; self.model='nvidia' if n==1 else 'gpt'
            def get_usage(self): return {}
        args=SimpleNamespace(task_seconds=30,issue='fix',image='fake',test_command=['pytest'],
              test_timeout=10,failure_code=1,allow_passing_baseline=False,attempts=2)
        results=[{'status':'failed','output':'bad'},{'status':'failed','output':'bad'},{'status':'passed','output':'ok'}]
        with tempfile.TemporaryDirectory() as d, patch('real_agent.prepare'), patch('real_agent.verify_command',side_effect=results):
            out=Path(d)/'run'; record=run_task(args,b'archive','abc',FakeLLM(),lambda _:FakeSandbox(),FakeAgent,out)
            self.assertEqual(record['status'],'verified_fix')
            self.assertEqual((out/'solution.patch').read_text(),'patch-2')
            self.assertEqual(json.loads((out/'summary.json').read_text())['status'],'verified_fix')

if __name__=='__main__': unittest.main()
