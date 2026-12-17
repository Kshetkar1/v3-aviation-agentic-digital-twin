"""Invented-source tests for read-only commitment candidates and explicit review."""
from copy import deepcopy
import json
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tests import test_prognosis_review as fixtures
from v3.forecast_selection import ForecastSelectionStore
from v3.prognosis_review import PrognosisReviewStore


class ForecastReviewBindingAPITests(unittest.TestCase):
    def setUp(self):
        import server
        self.server = server
        self.f = fixtures.PrognosisReviewTests(); self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        f = self.f
        f.study = fixtures.seal({**{k:v for k,v in f.study.items() if k != 'config_sha256'},
            'study_id': '1'*32, 'package_id': 'fixture-package'}, 'config_sha256')
        self.selection = ForecastSelectionStore(f.root/'selection')
        f.store = PrognosisReviewStore(f.root/'reviews', selection_store=self.selection)
        self.sources = Mock()
        self.sources.manifest = {'manifest_sha256': f.study['dataset']['manifest_sha256']}
        self.sources.list_tasks.return_value = [{'task_id':f.source['task_id']}]
        studies = Mock(); studies.get.return_value = f.study
        for name, value in [('ROOT', f.root), ('RUN_LOCK', threading.Lock()),
                            ('study_store', lambda:studies), ('real_research_store', lambda _:self.sources),
                            ('forecast_selection_store', lambda:self.selection),
                            ('prognosis_review_store', lambda:f.store)]:
            change=patch.object(server,name,value);change.start();self.addCleanup(change.stop)
        source_change=patch('v3.prognosis_review.review_source',return_value=f.source)
        self.source_lookup=source_change.start();self.addCleanup(source_change.stop)
        rules={'family_id':'invented-family','question':f.study['question'],
            'forecast_event':f.task['forecast_event'],'forecast_horizon':f.task['forecast_horizon'],
            'population':'Invented test population','entry_rule':'Landing begins',
            'cutoff_rule':f.task['observation_cutoff'],'unknown_rule':'Keep uncertainty',
            'provenance':['invented fixture']}
        rule=self.selection.save_protocol_draft(rules)
        release=self.selection.save_early_release_draft(rule['sha256'],f.study,f.source,f.payload['source_window'],
            {'reviewer':'fixture curator','scope':'PRIVATE_CURATOR_SCOPE',
             'timing_basis':'PRIVATE_CURATOR_TIMING','identity_checked':True,
             'timing_checked':True,'outcome_leakage_checked':True})
        self.packet=self.selection.selector_packet(rule['sha256'],release['sha256'],study=f.study,source=f.source)
        self.commit=self.selection.commit_draft(self.packet['sha256'],f.task,
            {'status':'eligible','reason':'PRIVATE_SELECTOR_REASON','selector':'PRIVATE_SELECTOR_ID',
             'evidence_quotes':[f.early]},study=f.study,source=f.source)
        self.http=server.make_server(0)
        self.thread=threading.Thread(target=self.http.serve_forever,daemon=True);self.thread.start()
        self.addCleanup(self.close)
        self.url='http://127.0.0.1:'+str(self.http.server_port)
        self.base='/api/studies/'+f.study['study_id']
        self.path=self.base+'/prognosis-candidate?task_id='+f.source['task_id']+'&packet_id='+self.packet['sha256']

    def close(self):
        self.http.shutdown();self.http.server_close();self.thread.join(3)

    def request(self,path,body=None):
        request=Request(self.url+path,data=None if body is None else json.dumps(body).encode(),
                        headers={} if body is None else {'Content-Type':'application/json'})
        try:
            with urlopen(request,timeout=5) as response:return response.status,json.load(response)
        except HTTPError as error:return error.code,json.load(error)

    def test_candidate_is_read_only_and_exposes_no_private_or_later_text(self):
        before={p:p.read_bytes() for p in self.f.root.rglob('*.json')}
        with patch('v3.providers.LiveProviders',side_effect=AssertionError('No provider')),\
             patch.object(self.f.store,'save_review',side_effect=AssertionError('No approval')),\
             patch.object(self.f.store,'load_reference',side_effect=AssertionError('No outcome')):
            code,data=self.request(self.path)
        self.assertEqual(code,200,data)
        self.assertEqual(data['provider_calls'],0)
        self.assertIs(data['outcome_text_returned'],False)
        candidate=data['candidate']
        self.assertFalse(candidate['approved']);self.assertFalse(candidate['execution_eligible'])
        self.assertEqual(candidate['task'],self.f.task)
        self.assertEqual(candidate['selection_commitment'],{'packet_id':self.packet['sha256'],
                                                          'commitment_sha256':self.commit['sha256']})
        self.assertEqual(before,{p:p.read_bytes() for p in self.f.root.rglob('*.json')})
        for secret in ('PRIVATE_', self.f.early,self.f.later,self.f.followup,'observation_text','"fields"'):
            self.assertNotIn(secret,json.dumps(data))

    def test_explicit_review_import_retains_binding_and_rechecks_dependencies(self):
        payload=deepcopy(self.f.payload)
        payload['selection_commitment']={'packet_id':self.packet['sha256'],'commitment_sha256':self.commit['sha256']}
        unchecked=deepcopy(payload);unchecked['review']['approved']=False
        self.assertEqual(self.request(self.base+'/prognosis-reviews',{'task_id':self.f.source['task_id'],'payload':unchecked})[0],400)
        code,saved=self.request(self.base+'/prognosis-reviews',{'task_id':self.f.source['task_id'],'payload':payload})
        self.assertEqual(code,201,saved);self.assertTrue(saved['approved'])
        self.assertEqual(saved['selection_commitment']['commitment_sha256'],self.commit['sha256'])
        (self.selection.root/'commitments'/f"{self.commit['sha256']}.json").unlink()
        code,_=self.request(self.base+'/prognosis-reviews?review_id='+saved['review_sha256'])
        self.assertEqual(code,404)

    def test_candidate_query_is_strict_and_missing_commitment_does_not_fall_back(self):
        for path in (self.base+'/prognosis-candidate',self.path+'&extra=1',
                     self.path+'&packet_id='+self.packet['sha256'],self.path.replace(self.packet['sha256'],'f'*64)):
            with self.subTest(path=path):self.assertEqual(self.request(path)[0],404)
        code,_=self.request(self.path+'&material_id='+self.f.source['sha256'])
        self.assertEqual(code,200)
        self.assertEqual(self.source_lookup.call_args.args[-1],self.f.source['sha256'])

