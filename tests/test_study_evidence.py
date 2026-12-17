"""Typed study releases use invented reviewed observations, never hidden answers."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import MagicMock, patch

from tests.test_evidence_eligibility import model, packet, rehash
from tests import test_study_service as fixtures
from v3.evidence_eligibility import validate_packet
from v3.execution_settings import ExecutionSettingsStore, ExecutionSettingsError
from v3.model_contracts import digest
from v3.study_evidence import StudyEvidenceStore, StudyEvidenceError
from v3.study_service import StudyService, StudyServiceError


def sealed(value,field):
    value=deepcopy(value);value[field]=digest(value);return value


class StudyEvidenceTests(TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve();self.store=StudyEvidenceStore(self.root/'evidence')
        self.model=model()
        self.study=sealed({'study_id':'a'*32,'package_id':'b'*32,'task_type':self.model['task_type'],
            'question':self.model['question'],'forecast_horizon':None,'dataset':{'manifest_sha256':'c'*64}},'config_sha256')
        self.review=sealed({'task_id':'task-example','approved':True,'source':{'ev_id':'test-event'},
            'observation_text':'The invented examination was inconclusive.','review':{'timing_basis':'Initial approved observations'}},'review_sha256')
        req=self.store.requirements(self.study,self.review,self.model)
        self.packet=packet(self.model,self.review['observation_text'])
        self.packet.update(req['evidence_binding']);rehash(self.packet)
        self.approval={'approved':True,'reviewer':self.packet['review']['reviewer'],'scope':self.packet['review']['scope']}

    def create(self):return self.store.create(self.study,self.review,self.model,self.packet,self.approval)

    def test_explicit_review_persists_exact_bindings_and_metadata_list(self):
        original=deepcopy((self.study,self.review,self.model,self.packet))
        with patch('v3.providers.urlopen',side_effect=AssertionError('No provider')):
            record=self.create();read=self.store.get(record['sha256'],self.study,self.review,self.model)
        self.assertEqual(record,read)
        self.assertEqual(record['evidence_binding'],{'case_id':'task-example','stage_id':'approved_observation','source_plan_sha256':self.review['review_sha256']})
        self.assertEqual((self.study,self.review,self.model,self.packet),original)
        rows=self.store.list_records(self.study['study_id'])
        self.assertEqual(rows[0]['sha256'],record['sha256'])
        self.assertNotIn('observation_text',rows[0]);self.assertNotIn('evidence_packet',rows[0])

    def test_missing_or_mismatched_approval_and_expected_states_are_rejected(self):
        for change in ('unapproved','reviewer','source','expected'):
            with self.subTest(change=change):
                p=deepcopy(self.packet);approval=deepcopy(self.approval)
                if change=='unapproved':approval['approved']=False
                if change=='reviewer':approval['reviewer']='Another reviewer'
                if change=='source':p['source_plan_sha256']='f'*64
                if change=='expected':p['expected_states']={'examination':'indeterminate'}
                rehash(p)
                with self.assertRaises(ValueError):self.store.create(self.study,self.review,self.model,p,approval)
        self.assertEqual(list((self.root/'evidence').glob('*.json')),[])

    def test_stale_review_text_model_and_study_fail_closed(self):
        record=self.create()
        for kind in ('text','model','study','review'):
            s,r,m=deepcopy((self.study,self.review,self.model))
            if kind=='text':r['observation_text']='Changed approved observations.'
            if kind=='review':r['review']['timing_basis']='Later time'
            if kind in ('text','review'):
                r.pop('review_sha256');r=sealed(r,'review_sha256')
            if kind=='model':m['label']='Changed model';rehash(m)
            if kind=='study':s['question']='Another question';s.pop('config_sha256');s=sealed(s,'config_sha256')
            with self.subTest(kind=kind),self.assertRaises(ValueError):self.store.get(record['sha256'],s,r,m)

    def test_filename_swap_and_path_traversal_rejected(self):
        record=self.create();wrong='f'*64
        (self.root/'evidence'/(wrong+'.json')).write_text(json.dumps(record))
        for value in (wrong,'../private',record['sha256']+'/extra'):
            with self.subTest(value=value),self.assertRaises(ValueError):self.store.get(value,self.study,self.review,self.model)


class StudyTypedConnectionTests(TestCase):
    create=StudyEvidenceTests.create
    def setUp(self):
        StudyEvidenceTests.setUp(self);outer=self
        class Studies:
            def get(self,identity):
                assert identity==outer.study['study_id'];return deepcopy(outer.study)
        class Source(fixtures.Source):
            manifest={'package_id':outer.study['package_id'],'manifest_sha256':outer.study['dataset']['manifest_sha256']}
            def latest_review(self,identity):return deepcopy(outer.review)
        self.source=Source();self.learning=fixtures.Learning()
        self.learning.plan['study_id']=self.study['study_id'];self.learning.plan['study_config_sha256']=self.study['config_sha256']
        self.learning.plan['dataset']['manifest_sha256']=self.study['dataset']['manifest_sha256']
        self.engine_calls=[]
        def engine(text,**kwargs):
            validate_packet(kwargs['evidence_packet'],kwargs['model_contract'],text,**kwargs['evidence_binding'])
            self.engine_calls.append(deepcopy(kwargs))
            kwargs['evidence_packet']['spans'][0]['text']='Mutation of caller copy'
            return {'status':'completed','after':{'text':'Invented result'},'events':[]}
        self.service=StudyService(self.root/'execution',Studies(),self.learning,self.source,engine,evidence=self.store)
        self.settings={'mode':'offline','task_scope':'full_study','shared_references':[],
            'source_policy_sha256':'1'*64,'shared_model_sha256':'2'*64,'model_contract':self.model}
        self.record=self.create()

    def test_missing_and_extra_task_packets_block_preparation(self):
        for mapping in (None,{}, {'task-example':self.record['sha256'],'extra-task':self.record['sha256']}):
            settings=deepcopy(self.settings)
            if mapping is not None:settings['evidence_review_ids']=mapping
            with self.subTest(mapping=mapping),self.assertRaises(StudyServiceError):
                self.service.prepare(self.study['study_id'],'learn-id',settings)
        self.assertEqual(self.learning.calls,0);self.assertEqual(self.engine_calls,[]);self.assertEqual(self.source.reference_reads,0)

    def test_both_arms_receive_same_frozen_packet_and_binding(self):
        settings={**self.settings,'evidence_review_ids':{'task-example':self.record['sha256']}}
        prepared=self.service.prepare(self.study['study_id'],'learn-id',settings)
        self.assertEqual(prepared['binding']['evidence_reviews']['task-example']['record_id'],self.record['sha256'])
        provider=MagicMock()
        for _ in range(3):self.service.run_step(prepared['plan']['sha256'],provider,budget=None,readiness=lambda *args:{'ready':True,'reasons':[]})
        self.assertEqual(len(self.engine_calls),2)
        self.assertEqual(self.engine_calls[0]['evidence_packet'],self.engine_calls[1]['evidence_packet'])
        self.assertEqual(self.engine_calls[0]['evidence_binding'],self.engine_calls[1]['evidence_binding'])
        self.assertEqual(self.store.get(self.record['sha256'],self.study,self.review,self.model),self.record)
        self.assertEqual(self.source.reference_reads,0)

    def test_review_change_after_prepare_blocks_before_learning_or_provider(self):
        settings={**self.settings,'evidence_review_ids':{'task-example':self.record['sha256']}}
        prepared=self.service.prepare(self.study['study_id'],'learn-id',settings)
        self.review['observation_text']='A changed approved observation.';self.review.pop('review_sha256');self.review=sealed(self.review,'review_sha256')
        provider=MagicMock()
        with self.assertRaises(ValueError):self.service.run_step(prepared['plan']['sha256'],provider,budget=None,readiness=lambda *args:{'ready':True,'reasons':[]})
        self.assertEqual(self.learning.calls,0);provider.complete.assert_not_called();self.assertEqual(self.engine_calls,[])

    def test_corrupt_packet_after_prepare_blocks_before_any_provider(self):
        prepared=self.service.prepare(self.study['study_id'],'learn-id',{**self.settings,'evidence_review_ids':{'task-example':self.record['sha256']}})
        path=self.store._path(self.record['sha256']);changed=deepcopy(self.record)
        changed['evidence_packet']['spans'][0]['text']='Changed'
        path.write_text(json.dumps(changed))
        provider=MagicMock()
        with self.assertRaises(ValueError):self.service.run_step(prepared['plan']['sha256'],provider,budget=None,readiness=lambda *args:{'ready':True,'reasons':[]})
        self.assertEqual(self.learning.calls,0);self.assertEqual(self.engine_calls,[]);provider.complete.assert_not_called()

    def test_settings_accept_only_saved_hash_map_for_policy_models(self):
        settings=ExecutionSettingsStore(self.root/'settings',None,self.service.io)
        valid={**self.settings,'evidence_review_ids':{'task-example':self.record['sha256']}}
        self.assertEqual(settings._resolve(valid)['evidence_review_ids'],valid['evidence_review_ids'])
        for version in ('paired_semantic_review_v1','paired_semantic_review_v2_blinded'):
            candidate={**valid,'semantic_evaluator':{'provider':'openai','model_id':'fixture','prompt_version':version}}
            self.assertEqual(settings._resolve(candidate)['semantic_evaluator']['prompt_version'],version)
        for values in ({'task-example':'../bad'},[],{'task-example':True}):
            with self.assertRaises(ExecutionSettingsError):settings._resolve({**self.settings,'evidence_review_ids':values})
        plain=deepcopy(self.model);plain['context'].pop('evidence_policy');rehash(plain)
        with self.assertRaises(ExecutionSettingsError):settings._resolve({**valid,'model_contract':plain})
