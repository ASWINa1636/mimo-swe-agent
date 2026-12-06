"""Offline tests; no API calls, cloud inference or pushes."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from integration import github_client as gh
import app as dashboard


class GitHubTests(unittest.TestCase):
    def test_url_validation(self):
        self.assertEqual(gh.parse_issue('https://github.com/pytoolz/toolz/issues/626'),('pytoolz/toolz',626))
        for url in ('http://github.com/a/b/issues/1','https://github.com.evil/a/b/issues/1','https://github.com/a/b/pull/1','https://github.com/a/b/issues/1?x=2','https://github.com/a/b/issues/0'):
            with self.assertRaises(ValueError): gh.parse_issue(url)

    @patch.object(gh,'public_api')
    def test_fetch_issue(self, api):
        api.side_effect=[{'full_name':'Owner/Repo','default_branch':'main','private':False},{'title':'Bug','body':'Details','state':'open'}]
        r=gh.fetch_issue('https://github.com/owner/repo/issues/2')
        self.assertEqual(r['description'],'Bug\n\nDetails');self.assertEqual(r['branch'],'main')

    @patch.object(gh,'public_api')
    def test_reject_pull_request(self,api):
        api.side_effect=[{'full_name':'a/b','default_branch':'main'}, {'pull_request':{}}]
        with self.assertRaises(ValueError): gh.fetch_issue('https://github.com/a/b/issues/1')

    def test_destination_rules(self):
        valid={'full_name':'me/repo','fork':True,'parent':{'full_name':'a/repo'},'permissions':{'push':True}}
        gh.validate_destination('a/repo','me/repo',valid)
        for invalid in ({**valid,'fork':False},{**valid,'permissions':{}},{**valid,'private':True},{**valid,'parent':{'full_name':'other/repo'}}):
            with self.assertRaises(ValueError): gh.validate_destination('a/repo','me/repo',invalid)

    @patch.object(gh,'run')
    def test_clone_only_public_https(self,run):
        run.side_effect=['','abc']
        with tempfile.TemporaryDirectory() as tmp:
            path,head=gh.clone_issue({'repo':'a/b','branch':'main'},Path(tmp)/'checkout')
        self.assertEqual(head,'abc');self.assertIn('https://github.com/a/b.git',run.call_args_list[0].args[0]);self.assertIn('--no-recurse-submodules',run.call_args_list[0].args[0])

    def test_reject_unverified_and_tampered(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'solution.patch';p.write_text('patch')
            meta={'repo':'a/b','head':'abc','branch':'main','number':1,'title':'Fix'}
            with self.assertRaises(ValueError): gh.publish_verified(meta,tmp,p,{},'me/b',gh.sha256(p),'job',tmp)
            summary={'status':'verified_fix','baseline':{'status':'failed'},'attempts':[{'verification':{'status':'passed'}}]}
            with self.assertRaisesRegex(ValueError,'changed after review'): gh.publish_verified(meta,tmp,p,summary,'me/b','0'*64,'job',tmp)

    @patch.object(gh,'gh_json')
    @patch.object(gh,'git')
    def test_stale_base(self,git,api):
        git.side_effect=['abc','def refs/heads/main']
        api.return_value={'full_name':'a/b','permissions':{'push':True}}
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'solution.patch';p.write_text('patch')
            meta={'repo':'a/b','head':'abc','branch':'main','number':1,'title':'Fix'}
            summary={'status':'verified_fix','source_commit':'abc','baseline':{'status':'failed'},'attempts':[{'verification':{'status':'passed'}}]}
            with self.assertRaisesRegex(ValueError,'branch changed'): gh.publish_verified(meta,tmp,p,summary,'a/b',gh.sha256(p),'job',tmp)

    @patch.object(gh,'gh')
    @patch.object(gh,'gh_json')
    @patch.object(gh,'run')
    @patch.object(gh,'git')
    def test_publish_draft(self,git,run,api,gh_cmd):
        git.side_effect=['abc','abc refs/heads/main','','','','src.py\0','']
        api.side_effect=[{'full_name':'me/b','fork':True,'parent':{'full_name':'a/b'},'permissions':{'push':True}},{'login':'me','id':123}]
        gh_cmd.return_value=json.dumps({'html_url':'https://github.com/a/b/pull/3','number':3})
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'solution.patch';p.write_text('patch')
            meta={'repo':'a/b','head':'abc','branch':'main','number':1,'title':'Fix'}
            summary={'status':'verified_fix','source_commit':'abc','baseline':{'status':'failed'},'attempts':[{'verification':{'status':'passed'}}]}
            result=gh.publish_verified(meta,tmp,p,summary,'me/b',gh.sha256(p),'abc123',tmp)
        self.assertEqual(result['number'],3)
        payload=json.loads(gh_cmd.call_args.kwargs['input']);self.assertTrue(payload['draft']);self.assertEqual(payload['head'],'me:mimo/fix-1-abc123');self.assertIn('https://github.com/me/b.git',run.call_args.args[0]);self.assertNotIn('--force',run.call_args.args[0])


class DashboardTests(unittest.TestCase):
    def setUp(self):
        dashboard.JOBS.clear();dashboard.ACTIVE=None
        self.client=TestClient(dashboard.app,base_url='http://127.0.0.1:8000')
        self.headers={'Origin':'http://127.0.0.1:8000','X-MiMo-Token':dashboard.TOKEN}
    def tearDown(self): dashboard.JOBS.clear();dashboard.ACTIVE=None
    def test_local_guard(self):
        self.assertEqual(self.client.post('/api/github/issue',json={'url':'x'}).status_code,403)
        self.assertEqual(self.client.get('/api/health',headers={'Host':'evil.test'}).status_code,403)
    @patch.object(dashboard.github,'fetch_issue')
    def test_issue_intake(self,fetch):
        fetch.return_value={'repo':'a/b','description':'Bug'}
        self.assertEqual(self.client.post('/api/github/issue',headers=self.headers,json={'url':'https://github.com/a/b/issues/1'}).json()['repo'],'a/b')
    @patch.object(dashboard.threading,'Thread')
    def test_start_github_job(self,thread):
        response=self.client.post('/api/tasks',headers=self.headers,json={'issue_url':'https://github.com/a/b/issues/1','issue':'Bug','public_code':True})
        self.assertEqual(response.status_code,202);thread.return_value.start.assert_called_once()
    def test_reject_both_inputs(self):
        response=self.client.post('/api/tasks',headers=self.headers,json={'repo':'some/path','issue_url':'https://github.com/a/b/issues/1','issue':'Bug','public_code':True})
        self.assertEqual(response.status_code,400)
    @patch.object(dashboard.threading,'Thread')
    def test_review_and_approval(self,thread):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);(p/'solution.patch').write_text('diff')
            dashboard.JOBS['abc']={'github':{'repo':'a/b'},'status':'verified_fix','result_dir':p}
            review=self.client.get('/api/tasks/abc/review').json()
            body={'destination':'me/b','digest':review['digest'],'approve':False}
            self.assertEqual(self.client.post('/api/tasks/abc/publish',headers=self.headers,json=body).status_code,400)
            body['approve']=True;body['digest']='0'*64
            self.assertEqual(self.client.post('/api/tasks/abc/publish',headers=self.headers,json=body).status_code,409)
            body['digest']=review['digest']
            self.assertEqual(self.client.post('/api/tasks/abc/publish',headers=self.headers,json=body).status_code,202)
            self.assertEqual(self.client.post('/api/tasks/abc/publish',headers=self.headers,json=body).status_code,409)
            thread.return_value.start.assert_called_once()

if __name__=='__main__': unittest.main()
