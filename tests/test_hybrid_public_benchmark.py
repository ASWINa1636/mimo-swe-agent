"""Offline tests; no provider or Docker calls."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from evaluation.hybrid_public_benchmark import Quota, Nemotron, run_task, report, NVIDIA, GPT


class HybridTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out=Path(self.tmp.name)
        self.quota=Quota(self.out/'quota.sqlite3')
        self.nvidia=Mock()
        self.groq=Mock()
        self.args=SimpleNamespace(max_output=2048,image='image',dataset='mbpp')
        self.task={'task_id':'Mbpp/2','prompt':'Write f','entry_point':'f'}
        self.checkpoint=Mock()
        self.groq.generate.return_value='def f(): return 1'
        self.groq.get_usage.return_value={}

    def test_daily_cap_persists(self):
        for i in range(50): self.assertIsNone(self.quota.reserve(100000+i*61))
        self.assertEqual(Quota(self.quota.path).reserve(104000),'daily_cap')
        self.assertIsNone(self.quota.reserve(190000))

    def test_minute_cap(self):
        for i in range(20): self.assertIsNone(self.quota.reserve(100000+i))
        self.assertEqual(self.quota.reserve(100020),'minute_cap')
        self.assertIsNone(self.quota.reserve(100061))

    def test_limit_cannot_exceed_free_cap(self):
        with self.assertRaises(ValueError): Quota(self.quota.path,51)

    @patch('evaluation.hybrid_public_benchmark.urlopen')
    def test_429_counts_and_blocks(self, call):
        call.side_effect=HTTPError('https://openrouter.ai',429,'rate limit',{},None)
        n=Nemotron('fake',self.quota)
        self.assertEqual(n.generate('test',2048)[1]['reason'],'http_429')
        self.assertEqual(n.generate('test',2048)[1]['status'],'skipped')
        self.assertEqual(self.quota.used(),1)
        self.assertEqual(call.call_count,1)

    @patch('evaluation.hybrid_public_benchmark.urlopen')
    def test_api_success(self, call):
        response={'choices':[{'message':{'content':'def f(): pass'},'finish_reason':'stop'}], 'model':NVIDIA,'usage':{'total_tokens':200}}
        call.return_value=io.BytesIO(json.dumps(response).encode())
        raw,info=Nemotron('fake',self.quota).generate('test',2048)
        self.assertEqual(info['usage']['total_tokens'],200)
        self.assertIn('def f',raw)
        self.assertEqual(json.loads(call.call_args.args[0].data)['model'],NVIDIA)

    @patch('evaluation.hybrid_public_benchmark.verify')
    def test_primary_success_no_fallback(self, verify):
        self.nvidia.generate.return_value=('code',{'status':'generated'})
        verify.return_value={'status':'evaluated','plus_pass':True}
        r=run_task(self.task,self.nvidia,self.groq,self.args,self.out,self.checkpoint)
        self.assertEqual(r['final_model'],NVIDIA)
        self.groq.generate.assert_not_called()

    @patch('evaluation.hybrid_public_benchmark.verify')
    def test_failed_primary_fallback(self, verify):
        self.nvidia.generate.return_value=('code',{'status':'generated'})
        verify.side_effect=[{'status':'evaluated','plus_pass':False},{'status':'evaluated','plus_pass':True}]
        r=run_task(self.task,self.nvidia,self.groq,self.args,self.out,self.checkpoint)
        self.assertEqual(r['final_model'],GPT)
        self.assertEqual(r['status'],'resolved')
        self.assertEqual(self.groq.generate.call_args.args[0],self.nvidia.generate.call_args.args[0])
        self.assertEqual(report([r],[self.task],1,{},self.quota,self.groq)['gpt_resolutions'],1)

    @patch('evaluation.hybrid_public_benchmark.verify')
    def test_daily_cap_direct_groq(self, verify):
        self.nvidia.generate.return_value=(None,{'status':'skipped','reason':'daily_cap'})
        verify.return_value={'status':'evaluated','plus_pass':True}
        r=run_task(self.task,self.nvidia,self.groq,self.args,self.out,self.checkpoint)
        self.assertEqual(r['final_model'],GPT)
        self.assertEqual(verify.call_count,1)

    @patch('evaluation.hybrid_public_benchmark.verify')
    def test_verifier_error_no_fallback(self, verify):
        self.nvidia.generate.return_value=('code',{'status':'generated'})
        verify.return_value={'status':'verifier_error'}
        r=run_task(self.task,self.nvidia,self.groq,self.args,self.out,self.checkpoint)
        self.assertEqual(r['status'],'verifier_error')
        self.groq.generate.assert_not_called()

    def test_groq_error_stops(self):
        self.nvidia.generate.return_value=(None,{'status':'skipped','reason':'daily_cap'})
        self.groq.generate.side_effect=RuntimeError('quota')
        r=run_task(self.task,self.nvidia,self.groq,self.args,self.out,self.checkpoint)
        self.assertEqual(r['status'],'generation_error')
        self.assertEqual(report([r],[self.task],1,{},self.quota,self.groq)['completed_tasks'],0)

if __name__=='__main__': unittest.main()
