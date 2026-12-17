import importlib.util
from pathlib import Path
import unittest
from copy import deepcopy

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('comparison_design',ROOT/'scripts/prepare_improvement_comparison.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

class ImprovementDesignTests(unittest.TestCase):
    def fixture(self):
        return {'sha256':'a'*64,'selected_tasks':[{'case_id':'exposed','observations_sha256':'b'*64}],
            'candidate_configuration':{'models':{'astra':{'model_id':'Sol'},'fable':{'model_id':'Fable'}}},
            'evaluator_identity':{'model_id':'Astra','prompt_version':'v4'},
            'frozen_learning_predictor':{'completed_reports':100},'source_policy_sha256':'c'*64,'screening_sha256':'d'*64}
    def test_only_profile_differs_between_new_arms_and_no_authority(self):
        source=self.fixture();before=deepcopy(source)
        routing={arm:[{'actor':'Fable','roles':['general']},{'actor':'Astra','roles':['general']}] for arm in ('without_history','with_history')}
        design=module.build_design(source,{'case_id':'exposed','observations_sha256':'b'*64},'pair',{'sha256':'e'*64},[],{},routing)
        self.assertEqual(design['constants']['frozen_coordinator_decisions'],routing)
        self.assertEqual(design['status'],'awaiting_source_packets')
        self.assertEqual(source,before)
        a,b=deepcopy(design['arms'][1]),deepcopy(design['arms'][2])
        a.pop('id');b.pop('id');a.pop('prompt_profile');b.pop('prompt_profile')
        self.assertEqual(a,b)
        self.assertFalse(design['constants']['new_web_search_allowed'])
        self.assertEqual(design['cost_review']['authorized_new_spend_usd'],'0')
        self.assertIsNone(design['cost_review']['new_call_estimate_usd'])
        self.assertIn('meaning-based',design['quality_review']['grading'])
    def test_role_packets_are_frozen_and_must_match_conditions(self):
        routing={arm:[{'actor':'Fable','roles':['general']},{'actor':'Astra','roles':['general']}] for arm in ('without_history','with_history')}
        packet=[{'id':'source-1','title':'General principles','url':'https://example.org/manual','text':'A relevant general principle.'}]
        inventory={'baseline_pair_id':'pair','role_packets':{'general':{'without_history':packet,'with_history':deepcopy(packet)}}}
        args=(self.fixture(),{'case_id':'exposed','observations_sha256':'b'*64},'pair',{},[],{},routing)
        design=module.build_design(*args,inventory)
        self.assertEqual(design['status'],'prepared_not_authorized')
        self.assertEqual(design['constants']['frozen_source_inventory'],inventory)
        inventory['role_packets']['general']['with_history'][0]['text']='Changed source'
        with self.assertRaises(ValueError):module.build_design(*args,inventory)

    def test_new_unexposed_or_changed_clues_rejected(self):
        for contract in ({'case_id':'fresh','observations_sha256':'b'*64},
                         {'case_id':'exposed','observations_sha256':'f'*64}):
            with self.assertRaises(ValueError):module.build_design(self.fixture(),contract,'pair',{},[],{})

if __name__=='__main__':unittest.main()
