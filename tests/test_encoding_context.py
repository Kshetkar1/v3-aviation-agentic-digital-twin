"""Encoding context handoff: invented contracts and actors, no provider calls."""
from copy import deepcopy
import unittest

from tests.test_model_parameters import contract, snapshot
from tests.test_shared_initial_parameters import OfflineActors
from v3.engine import demo, run
from v3.model_contracts import digest


class EncodingContextTests(unittest.TestCase):
    def test_approved_model_context_and_coding_order_reach_astra_unchanged(self):
        model=contract()
        model['context']={
            'component':'Invented component for an offline handoff check',
            'coding_order':['Apply the first reviewed rule','Apply the second reviewed rule'],
            'missing_information':'Leave unreported evidence unmapped',
            'review_metadata':{'scope':'Software handoff only'}
        }
        model['nodes'][1]['coding']='Apply the ordered rules in context.coding_order.'
        model['sha256']=digest({k:v for k,v in model.items() if k!='sha256'})
        parameters=snapshot(c=model)
        original=deepcopy(model)
        captured=[]
        class Actors(OfflineActors):
            def complete(self,actor,stage,value):
                if stage=='encode':captured.append((actor,deepcopy(value)))
                return super().complete(actor,stage,value)
        result=run(demo()['narrative'],mode='live',providers=Actors(),
                   task={'task_type':'diagnosis','question':model['question'],
                         'observation_cutoff':'Invented offline observation stage',
                         'forecast_event':None,'forecast_horizon':None},
                   model_contract=model,parameter_snapshot=parameters,
                   admitted_model={'model':deepcopy(parameters['model']),
                                   'review':{'status':'reviewed','reviewer':'Offline algebra fixture',
                                             'scope':'Software handoff only',
                                             'parameter_sources':['parameter-snapshot:'+parameters['sha256']]}})
        self.assertEqual(result['status'],'completed')
        self.assertEqual(len(captured),1)
        actor,payload=captured[0]
        self.assertEqual(actor,'astra')
        self.assertEqual(payload['context']['model_context'],original['context'])
        self.assertEqual(payload['context']['model_context']['coding_order'],original['context']['coding_order'])
        self.assertEqual(payload['context']['observation_coding'][1]['coding'],model['nodes'][1]['coding'])
        self.assertEqual(model,original)
        payload['context']['model_context']['coding_order'].append('Changed only in captured copy')
        self.assertEqual(model,original)
        self.assertNotIn('expected_evidence',payload['context'])
