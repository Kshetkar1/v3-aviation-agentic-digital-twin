"""Returned planning failures keep usage without executing/trimming the plan."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from v3.research_tools import SpecialistResearch,ResearchPlanError
from v3.providers import ProviderError


class ResearchPlanReceiptTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.requests=[];self.fetches=[]
        self.urls=['https://example.test/one','https://example.test/two','https://example.test/three']
        outer=self
        class Gateway:
            root=Path(outer.temp.name).resolve()
            policy={'mode':'frozen','sources':[{'url':u} for u in outer.urls]}
            policy_sha256='a'*64
            def safe_sources(self,condition):return [{'url':u} for u in outer.urls]
            def retrieve(self,url,condition,query):
                outer.fetches.append(url)
                return {'decision':'allowed','receipt':{'receipt_id':'source','reason':'Allowed fixture'},
                        'content':{'source_id':'source','url':url,'text':'Invented engineering reference.'}}
        self.gateway=Gateway()
        self.packet={'request':{'private_url':'https://private.example/plan'},
                     'response':{'model':'fixture-model','usage':{'input_tokens':123,'output_tokens':45},'latency_ms':10,'scripted':False},
                     'data':{'sources':[]}}
        class Provider:
            def complete(self,actor,stage,task):
                outer.requests.append((actor,stage,deepcopy(task)));return deepcopy(outer.packet)
        self.provider=Provider()

    def source(self,index):return {'url':self.urls[index],'query':'generic engineering'}

    def saved_packet(self):
        files=list((self.gateway.root/'private_plans').glob('*.json'))
        self.assertEqual(len(files),1)
        return json.loads(files[0].read_text())

    def test_limit_is_explicit_and_failure_saved_before_validation(self):
        self.packet['data']['sources']=[self.source(i) for i in range(3)]
        with self.assertRaises(ResearchPlanError) as caught:
            SpecialistResearch(self.gateway,self.provider,max_sources=2)('mechanical',{})
        error=caught.exception
        self.assertEqual(error.reason_code,'source_limit_exceeded')
        self.assertEqual(error.response['usage'],self.packet['response']['usage'])
        self.assertEqual(error.planning_receipt['returned_source_count'],3)
        self.assertEqual(error.planning_receipt['max_sources'],2)
        self.assertIsNotNone(error.private_plan_id)
        self.assertEqual(self.saved_packet(),self.packet)
        self.assertEqual(self.fetches,[]);self.assertEqual(len(self.requests),1)
        self.assertIn('at most 2',self.requests[0][2]['instructions'])
        self.assertEqual(self.requests[0][2]['context']['max_sources'],2)
        self.assertNotIn('private.example',json.dumps(error.planning_receipt))
        self.assertNotIn('example.test',json.dumps(error.planning_receipt))

    def test_malformed_list_has_distinct_reason_and_keeps_usage(self):
        self.packet['data']['sources']={'wrong':'shape'}
        with self.assertRaises(ResearchPlanError) as caught:SpecialistResearch(self.gateway,self.provider)('general',{})
        self.assertEqual(caught.exception.reason_code,'malformed_source_list')
        self.assertEqual(caught.exception.response['usage']['input_tokens'],123)
        self.assertEqual(self.saved_packet(),self.packet)
        self.assertEqual(self.fetches,[])

    def test_frozen_inventory_is_checked_for_entire_plan_before_fetch(self):
        self.packet['data']['sources']=[self.source(0),{'url':'https://other.example/not-allowed','query':'engineering'}]
        with self.assertRaises(ResearchPlanError) as caught:SpecialistResearch(self.gateway,self.provider)('general',{})
        self.assertEqual(caught.exception.reason_code,'source_not_in_frozen_inventory')
        self.assertEqual(self.fetches,[])
        self.assertEqual(self.saved_packet(),self.packet)

    def test_malformed_entry_does_not_fetch_prior_valid_entry(self):
        self.packet['data']['sources']=[self.source(0),{'url':self.urls[1]}]
        with self.assertRaises(ResearchPlanError) as caught:SpecialistResearch(self.gateway,self.provider)('general',{})
        self.assertEqual(caught.exception.reason_code,'malformed_source_entry')
        self.assertEqual(self.fetches,[])

    def test_valid_bounded_plan_preserves_receipt_and_full_sources(self):
        self.packet['data']['sources']=[self.source(0),self.source(1)]
        result=SpecialistResearch(self.gateway,self.provider,max_sources=2)('general',{})
        self.assertEqual(len(result['references']),2)
        self.assertEqual(self.fetches,self.urls[:2])
        self.assertEqual(set(result['planning_receipt']),{'request','response'})
        self.assertEqual(result['planning_receipt']['response']['usage']['output_tokens'],45)
        self.assertEqual(self.saved_packet(),self.packet)

    def test_storage_failure_preserves_usage_and_is_sanitized(self):
        with patch('v3.research_tools._write',side_effect=OSError('/private/secret/path')):
            with self.assertRaises(ResearchPlanError) as caught:SpecialistResearch(self.gateway,self.provider)('general',{})
        self.assertEqual(caught.exception.reason_code,'private_plan_storage_failed')
        self.assertEqual(caught.exception.response['usage']['input_tokens'],123)
        self.assertNotIn('/private/',str(caught.exception))
        self.assertIsNone(caught.exception.private_plan_id)
        self.assertEqual(self.fetches,[])

    def test_provider_failure_is_not_retried_or_wrapped_without_receipt(self):
        original=ProviderError('Invented provider failure',response={'usage':{'input_tokens':1}})
        with patch.object(self.provider,'complete',side_effect=original) as call:
            with self.assertRaises(ProviderError) as caught:SpecialistResearch(self.gateway,self.provider)('general',{})
        self.assertIs(caught.exception,original);call.assert_called_once();self.assertEqual(self.fetches,[])
