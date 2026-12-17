"""Invented long observations exercise shared bounds without provider calls."""
from copy import deepcopy
from hashlib import sha256
import unittest
from unittest.mock import patch

import test_study_service as service_fixture
from test_evidence_eligibility import model, packet
from v3.input_limits import MAX_NARRATIVE_CHARACTERS
from v3.engine import run, demo, ScriptedProviders, RunError
from v3.model_contracts import digest
from v3.batches import validate_request, BatchError
from v3.cases import CaseStore, CaseError
from v3.evaluation_protocol import VERSION, evaluation_context, EvaluationProtocolError
from v3.explanations import validate_explanation_graph, ExplanationError
from v3.evidence_eligibility import validate_packet, EvidenceEligibilityError
from v3.study_evidence import requirements, StudyEvidenceError
from v3.observation_drafts import validate_selection, ObservationDraftError
from v3.rollout_model import _measurement, RolloutModelError
from v3.observation_review import _selection
from v3.real_research import RealResearchError


def narrative(size):
    base=demo()['narrative']
    return base+' '+('é'*(size-len(base)-1))


def sealed(value,key):
    value=deepcopy(value);value[key]=digest(value);return value


class CurrentInputLimitTests(unittest.TestCase):
    def test_actual_engine_reaches_final_writer_at_30425_and_40000(self):
        self.assertEqual(MAX_NARRATIVE_CHARACTERS,40000)
        for size in [30425,MAX_NARRATIVE_CHARACTERS]:
            original=narrative(size)
            with patch('v3.providers.urlopen',side_effect=AssertionError('No paid or network call')):
                result=run(original,mode='live',providers=ScriptedProviders())
            self.assertEqual(result['status'],'completed')
            self.assertEqual(result['narrative'],original)
            self.assertTrue(result['after']['text'])
            self.assertEqual(sha256(result['narrative'].encode()).hexdigest(),sha256(original.encode()).hexdigest())
            self.assertGreater(len(original.encode()),len(original))

    def test_engine_rejects_over_limit_before_constructing_provider(self):
        with patch('v3.engine.LiveProviders',side_effect=AssertionError('No provider construction')):
            with self.assertRaises(RunError):run(narrative(MAX_NARRATIVE_CHARACTERS+1),mode='live')

    def test_whole_narrative_bound_for_explanation_and_v3_context(self):
        text=narrative(MAX_NARRATIVE_CHARACTERS)
        quote='charging-system warning illuminates'
        graph={'nodes':[{'id':'observed','label':quote,'kind':'observation','evidence':[quote],'explanation':'Reported warning.'}],
               'edges':[],'roots':['observed']}
        task={'task_type':'diagnosis','question':'What explains this?','observation_cutoff':'Retrospective observations',
              'forecast_event':None,'forecast_horizon':None}
        self.assertTrue(validate_explanation_graph(graph,text,'Invented fixture'))
        self.assertEqual(evaluation_context(task,text)['observation_text'],text)
        with self.assertRaises(ExplanationError):validate_explanation_graph(graph,text+'x','Invented fixture')
        with self.assertRaises(EvaluationProtocolError):evaluation_context(task,text+'x')

    def test_typed_current_observations_and_spans_share_limit(self):
        text=narrative(MAX_NARRATIVE_CHARACTERS);m=model();p=packet(m,text)
        validate_packet(p,m,text)
        study=sealed({'study_id':'a'*32,'package_id':'b'*32,'task_type':m['task_type'],
            'question':m['question'],'forecast_horizon':None,'dataset':{'manifest_sha256':'c'*64}},'config_sha256')
        review=sealed({'task_id':'task-fixture','approved':True,'observation_text':text},'review_sha256')
        self.assertEqual(requirements(study,review,m)['observation_text'],text)
        longer=text+'x';p=packet(m,longer)
        with self.assertRaises(EvidenceEligibilityError):validate_packet(p,m,longer)
        review=sealed({'task_id':'task-fixture','approved':True,'observation_text':longer},'review_sha256')
        with self.assertRaises(StudyEvidenceError):requirements(study,review,m)

    def test_draft_quotes_and_rollout_source_span_preserve_full_text(self):
        text=narrative(MAX_NARRATIVE_CHARACTERS)
        draft={'status':'draft','source_field':'narr_accp','spans':[{'quote':text}],
               'reason':'Invented source only','timing_basis':'Retrospective fixture'}
        material={'fields':{'narr_accp':text,'narr_accf':''}}
        self.assertEqual(validate_selection(draft,material)['observation_preview'],text)
        point={'id':'sample','speed_knots':30,'remaining_feet':1000,'source_quote':text,'source_span_id':'span'}
        self.assertEqual(_measurement(point)['source_quote'],text)
        longtext=text+'x';draft['spans'][0]['quote']=longtext;material['fields']['narr_accp']=longtext
        with self.assertRaises(ObservationDraftError):validate_selection(draft,material)
        with self.assertRaises(RolloutModelError):_measurement({**point,'source_quote':longtext})

    def test_cases_and_batch_inputs_use_same_raw_character_limit(self):
        text=narrative(MAX_NARRATIVE_CHARACTERS)
        cases=object.__new__(CaseStore)
        submitted,cumulative,accepted,duplicates=cases._merge_evidence([], [{'id':'one','text':text}])
        self.assertEqual(cumulative[0]['text'],text)
        with self.assertRaises(CaseError):cases._merge_evidence(cumulative,[{'id':'two','text':'extra'}])
        batch={'label':'Offline fixture','max_parallel':2,'runs':[{'label':'one','narrative':text,
            'mode':'live','condition':'without_history','historical_reports':[]}]}
        batch['runs'].append(deepcopy(batch['runs'][0]))
        self.assertEqual(validate_request(batch)['runs'][0]['narrative'],text)
        batch['runs'][0]['narrative']=text+' '
        with self.assertRaises(BatchError):validate_request(batch)


    def test_review_selection_matches_execution_limit_without_capping_raw_fields(self):
        text=narrative(MAX_NARRATIVE_CHARACTERS)
        material={'fields':{'narr_accp':text+' extra unselected source material','narr_accf':''}}
        self.assertEqual(_selection(material,'narr_accp',[{'start':0,'end':len(text)}]),text)
        with self.assertRaises(RealResearchError):
            _selection(material,'narr_accp',[{'start':0,'end':len(text)+1}])


class FullStudyLongInputPreparationTests(unittest.TestCase):
    def setUp(self):service_fixture.StudyServiceTests.setUp(self)

    def test_30425_full_study_packet_prepares_unchanged_without_providers(self):
        review=self.source.latest_review('task-example');text=narrative(30425)
        review['observation_text']=text;self.source.latest_review=lambda _:deepcopy(review)
        settings={**self.settings,'semantic_evaluator':{'provider':'offline','model_id':'fixture-judge','prompt_version':VERSION}}
        with patch('v3.providers.LiveProviders',side_effect=AssertionError('No provider')),patch('v3.providers.urlopen',side_effect=AssertionError('No network')):
            prepared=self.service.prepare('study','learn-id',settings)
        task=prepared['plan']['plan']['tasks'][0]
        self.assertEqual(task['narrative'],text)
        self.assertEqual(task['observations_sha256'],digest(text))
        self.assertEqual(prepared['binding']['scope'],'full_study')
        self.assertEqual(self.learning.calls,0)
        self.assertEqual(self.source.reference_reads,0)
        review['observation_text']=narrative(MAX_NARRATIVE_CHARACTERS)+' '
        with self.assertRaises(ValueError):self.service.prepare('study','learn-id',settings)
