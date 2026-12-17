"""The provider gets the opaque keys it must return, never placeholder names."""
from pathlib import Path
import tempfile
import unittest

from v3.runtime_capabilities import semantic_matcher


class RuntimeSemanticV2Tests(unittest.TestCase):
    def test_schema_uses_only_supplied_opaque_answer_keys(self):
        calls=[]
        class Provider:
            configuration={'models':{'reviewer':{'provider':'fixture','model_id':'review-model'}}}
            def complete(self,actor,stage,task):
                calls.append((actor,stage,task))
                return {'data':{'scores':{}}}
        with tempfile.TemporaryDirectory() as directory:
            settings={'semantic_evaluator':{'provider':'fixture','model_id':'review-model',
                      'prompt_version':'paired_semantic_review_v2_blinded'}}
            callback=semantic_matcher(settings,Provider(),Path(directory))
            payload={'predictions':{'answer_2':{'text':'Invented answer','leading':None,'candidates':[]}}}
            callback(payload)
            self.assertEqual(set(calls[0][2]['output_schema']['scores']),{'answer_2'})
            self.assertEqual(calls[0][2]['context'],payload)
            self.assertNotIn('with_history',str(calls[0]))

    def test_legacy_schema_remains_unchanged(self):
        calls=[]
        class Provider:
            configuration={'models':{'reviewer':{'provider':'fixture','model_id':'review-model'}}}
            def complete(self,actor,stage,task):
                calls.append(task)
                return {'data':{'scores':{}}}
        with tempfile.TemporaryDirectory() as directory:
            settings={'semantic_evaluator':{'provider':'fixture','model_id':'review-model',
                      'prompt_version':'paired_semantic_review_v1'}}
            semantic_matcher(settings,Provider(),Path(directory))({'predictions':{}})
            self.assertEqual(set(calls[0]['output_schema']['scores']),{'condition'})
            self.assertNotIn('opaque',calls[0]['instructions'])
