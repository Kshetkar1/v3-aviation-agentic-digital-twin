"""Offline identity between pure sizing envelopes and real adapter envelopes."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch
from v3.providers import LiveProviders, completion_request_body, provider_request_bytes, MAX_PROVIDER_REQUEST_BYTES
from v3.history_packing import pack_history_task, HistoryPackingError
from v3.model_contracts import digest
from v3.engine import ScriptedProviders


class ProviderWireEnvelopeTests(unittest.TestCase):
    def test_partial_scripted_identity_is_not_treated_as_live_transport_configuration(self):
        provider=ScriptedProviders()
        provider.configuration={'models':{'astra':{'model_id':'fixture'}}}
        frozen=deepcopy(provider.configuration)
        for actor in ('astra','fable'):
            body=provider.request_body(actor,{'fixture':True})
            self.assertEqual(body['model'],'fixture')
            self.assertEqual(json.loads(body['input']),{'fixture':True})
        self.assertEqual(provider.configuration,frozen)
        real=object.__new__(LiveProviders);real.configuration=frozen
        with patch('v3.providers._credential',side_effect=AssertionError('No key access')):
            with self.assertRaises((KeyError,RuntimeError)):
                real.request_body('astra',{'fixture':True})

    def test_sizing_body_is_the_exact_complete_body_for_both_providers(self):
        task={'instructions':'Return JSON','context':{'unicode':'é雪\\"'*30},'output_schema':{'ok':'boolean'}}
        for name in ['openai','anthropic']:
            provider=object.__new__(LiveProviders)
            provider.configuration={'models':{'astra':{'provider':name,'model_id':'fixture-model'}}}
            expected=provider.request_body('astra',task)
            captured=[]
            def post(url,headers,body,key):
                captured.append(body)
                result={'model':'fixture-model'}
                if name=='openai':result.update(status='completed',output=[{'type':'message','content':[{'type':'output_text','text':'{"ok":true}'}]}])
                else:result.update(stop_reason='end_turn',content=[{'type':'text','text':'{"ok":true}'}])
                return result,0
            with patch('v3.providers._credential',return_value='invented-test-key'),patch.object(provider,'_post',side_effect=post):
                packet=provider.complete('astra','fixture',task)
            self.assertEqual(captured,[expected])
            self.assertEqual(packet['request'],expected)
            self.assertEqual(provider_request_bytes(expected),len(json.dumps(captured[0],allow_nan=False).encode('utf-8')))
            self.assertNotIn('invented-test-key',json.dumps(expected))

    def test_whole_note_packing_preserves_original_and_every_role_qualifier(self):
        notes=[{'text':'é'*1990+str(i),'quote':'雪'*4990+str(i),'report_id':'report-'+'a'*24,
                'quote_fields':['narr_accp'],'status':'model_interpretation_not_independently_verified'} for i in range(24)]
        history={'knowledge_version':'f'*64,'role':'general','state':{'role':'general','status':'notes_added',
          'before':{'note_count':0,'report_ids':[]},'after':{'note_count':24,'report_ids':['report-'+'a'*24],'notes':notes},
          'limitations':['Keep this qualification unchanged.']},'limitation':'Historical only','historical_context_is_current_evidence':False}
        task={'instructions':'Fixture','context':{'current_narrative':'x'*40000,'historical_knowledge':history},'output_schema':{}}
        original=deepcopy(task);config={'models':{'astra':{'provider':'openai','model_id':'fixture'}}}
        body=lambda t:completion_request_body(config,'astra',t)
        packed,receipt=pack_history_task(task,body)
        self.assertEqual(task,original)
        self.assertLessEqual(provider_request_bytes(body(packed)),MAX_PROVIDER_REQUEST_BYTES)
        self.assertGreater(len(receipt['omitted_note_ids']),0)
        actual=packed['context']['historical_knowledge']['state']
        self.assertEqual(actual['limitations'],history['state']['limitations'])
        self.assertEqual([digest(n) for n in actual['after']['notes']],receipt['included_note_ids'])
        self.assertEqual(set(receipt['included_note_ids']+receipt['omitted_note_ids']),{digest(n) for n in notes})
        self.assertEqual(receipt['wire_bytes'],provider_request_bytes(body(packed)))
        self.assertEqual(pack_history_task(task,body),(packed,receipt))

    def test_base_overflow_never_truncates_current_input(self):
        task={'instructions':'Fixture','context':{'current_narrative':'雪'*100000,
          'historical_knowledge':{'role':'general','knowledge_version':'f'*64,'state':{'after':{'notes':[]}}}},'output_schema':{}}
        config={'models':{'astra':{'provider':'anthropic','model_id':'fixture'}}};original=deepcopy(task)
        with self.assertRaises(HistoryPackingError) as caught:
            pack_history_task(task,lambda t:completion_request_body(config,'astra',t))
        self.assertEqual(task,original)
        self.assertGreater(caught.exception.packing_receipt['base_wire_bytes'],MAX_PROVIDER_REQUEST_BYTES)
