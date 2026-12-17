"""Invented per-task numerical bindings; no real inputs or provider calls."""
from copy import deepcopy
import json
import hashlib
from pathlib import Path
import unittest
from unittest.mock import MagicMock

from tests import test_study_evidence as typed_fixtures
sealed = typed_fixtures.sealed
from tests.test_model_parameters import snapshot, context, event, update_args
from v3.table_updates import update_parameter_snapshot
from v3.execution_settings import ExecutionSettingsStore, ExecutionSettingsError, validate_task_model_bindings
from v3.model_contracts import digest
from v3.study_service import StudyServiceError


class TaskModelBindingTests(unittest.TestCase):
    def setUp(self):
        f = self.f = typed_fixtures.StudyTypedConnectionTests(); f.setUp(); self.addCleanup(f.doCleanups)
        self.service = f.service
        other = deepcopy(f.review); other['task_id'] = 'task-other'; other['source']['ev_id'] = 'other-event'
        other['observation_text'] = 'A different invented observed warning.'
        other = sealed({k:v for k,v in other.items() if k != 'review_sha256'}, 'review_sha256')
        self.reviews = {f.review['task_id']: f.review, other['task_id']: other}
        f.source.list_tasks = lambda: [{'task_id':k, 'event_date':'2000-01-01', 'review_status':'approved', 'source':v['source']} for k,v in self.reviews.items()]
        f.source.latest_review = lambda key: deepcopy(self.reviews[key])
        self.calls = []
        def engine(text, **kwargs):
            self.calls.append((text, deepcopy(kwargs)))
            return {'status':'completed', 'after':{'text':'Invented saved answer'}, 'events':[]}
        self.service.engine = engine
        baseline = snapshot(c=f.model, source=context())
        history = snapshot(c=f.model, source=context('learn-event'))
        def admission(table):
            return {'model':deepcopy(table['model']), 'review':{'status':'reviewed','reviewer':'Offline fixture',
                'scope':'Invented applicability only', 'parameter_sources':['parameter-snapshot:'+table['sha256']]}}
        self.binding = {'model_contract':f.model, 'baseline_parameter_snapshot':baseline,
            'history_parameter_snapshot':history, 'baseline_admitted_model':admission(baseline),
            'history_admitted_model':admission(history), 'evidence_review_id':f.record['sha256'],
            'applicability_review':{'approved':True,'reviewer':'PRIVATE_REVIEWER','scope':'PRIVATE_APPLICABILITY'}}
        self.settings = {k:v for k,v in f.settings.items() if k != 'model_contract'}
        self.settings['source_policy_sha256']='a'*64
        self.settings['task_model_bindings'] = {'task-example':self.binding}
        self.provider = MagicMock()

    def prepare(self, settings=None):
        return self.service.prepare(self.f.study['study_id'], 'learn-id', settings or self.settings)

    def step(self, pid, **kwargs):
        return self.service.run_step(pid, self.provider, budget=None,
            readiness=lambda *a:{'ready':True,'reasons':[]}, **kwargs)

    def test_mixed_tasks_keep_exact_per_pair_tables_and_unbound_unavailable(self):
        result = self.prepare(); pid = result['plan']['sha256']
        tasks = result['plan']['plan']['tasks']
        self.assertIn('numerical_binding', tasks[0]); self.assertNotIn('numerical_binding', tasks[1])
        self.assertEqual(result['status']['numerical_coverage']['reviewed_numerical_bindings'], 1)
        self.assertEqual(result['status']['numerical_coverage']['numerical_unavailable_tasks'], 1)
        self.step(pid) # learning
        self.step(pid); self.step(pid) # bound pair
        self.step(pid) # evaluate
        self.step(pid); self.step(pid) # unbound pair
        self.assertEqual(len(self.calls), 4)
        for _, kwargs in self.calls[:2]:
            self.assertEqual(kwargs['model_contract']['sha256'], self.binding['model_contract']['sha256'])
            self.assertIn('evidence_packet', kwargs)
            self.assertNotIn('PRIVATE_APPLICABILITY', json.dumps({k:v for k,v in kwargs.items() if k not in ('providers','cancel_check')}))
            self.assertNotIn('PRIVATE_REVIEWER', json.dumps({k:v for k,v in kwargs.items() if k not in ('providers','cancel_check')}))
        self.assertEqual(self.calls[0][1]['parameter_snapshot']['sha256'], self.binding['baseline_parameter_snapshot']['sha256'])
        self.assertEqual(self.calls[1][1]['parameter_snapshot']['sha256'], self.binding['history_parameter_snapshot']['sha256'])
        for _, kwargs in self.calls[2:]:
            for key in ('model_contract','parameter_snapshot','admitted_model','evidence_packet'):
                self.assertNotIn(key, kwargs)
        state = self.service.runner.status(pid)
        pairs = [self.service.runner.pairs.get(i)['pair']['contract'] for i in state['pair_ids']]
        self.assertEqual(pairs[0]['numerical_model_contract_sha256'], self.f.model['sha256'])
        self.assertEqual(pairs[0]['baseline_table_sha256'], self.binding['baseline_parameter_snapshot']['sha256'])
        self.assertIsNone(pairs[1]['baseline_table_sha256']); self.assertIsNone(pairs[1]['history_table_sha256'])
        self.assertNotIn('numerical_model_contract_sha256',pairs[1])
        self.assertTrue(all(p['shared_model_sha256']=='2'*64 for p in pairs))

    def test_wrong_task_question_approval_and_global_update_are_rejected(self):
        for mutation in ('unknown_task','false_review','wrong_condition','wrong_question','global_policy','global_model'):
            value = deepcopy(self.settings)
            if mutation=='unknown_task':value['task_model_bindings']['unknown']=value['task_model_bindings'].pop('task-example')
            elif mutation=='false_review':value['task_model_bindings']['task-example']['applicability_review']['approved']=False
            elif mutation=='wrong_condition':value['task_model_bindings']['task-example']['history_parameter_snapshot']=self.binding['baseline_parameter_snapshot']
            elif mutation=='wrong_question':
                self.f.study['question']='An unrelated study question'
            elif mutation=='global_policy':value['table_update_policy']={}
            else:value['model_contract']=self.f.model
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):self.prepare(value)
            if mutation=='wrong_question':self.f.study['question']=self.f.model['question']
        self.assertEqual(self.calls,[]);self.assertEqual(self.f.learning.calls,0)

    def test_source_change_blocks_before_learning_and_guard_gets_exact_snapshots(self):
        pid=self.prepare()['plan']['sha256'];seen=[]
        self.service.validate_parameter_sources(pid, lambda d:(seen.append(d) or {'status':'allowed','prepared_request_sha256':d['sha256'],'policy_sha256':self.settings['source_policy_sha256']}))
        self.assertEqual(len(seen),2)
        for d in seen:
            self.assertEqual(d['purpose'],'prediction_parameter_source_validation')
            self.assertEqual(d['sha256'],digest({k:v for k,v in d.items() if k!='sha256'}))
        changed=deepcopy(self.reviews['task-example']);changed['observation_text']='Changed';changed=sealed({k:v for k,v in changed.items() if k!='review_sha256'},'review_sha256');self.reviews['task-example']=changed
        with self.assertRaises(ValueError):self.step(pid)
        self.assertEqual(self.calls,[]);self.assertEqual(self.f.learning.calls,0)

    def test_explicit_empty_map_does_not_create_numerical_coverage(self):
        result=self.prepare({**self.settings,'task_model_bindings':{}})
        self.assertEqual(result['status']['numerical_coverage']['reviewed_numerical_bindings'],0)
        self.assertEqual(result['status']['numerical_coverage']['numerical_unavailable_tasks'],2)
        self.assertTrue(all('numerical_binding' not in t for t in result['plan']['plan']['tasks']))

    def test_runner_rejects_missing_null_extra_and_unavailable_bindings(self):
        original=self.prepare()['plan']['plan']
        for mutation in ('missing','null','unknown_hash','unavailable','unselected','global_table'):
            value=deepcopy(original)
            if mutation=='missing':value['tasks'][0].pop('numerical_binding')
            elif mutation=='null':value['tasks'][0]['numerical_binding']=None
            elif mutation=='unknown_hash':value['tasks'][0]['numerical_binding']['baseline_table_sha256']='f'*64
            elif mutation=='unavailable':
                task=value['tasks'][0]
                task.update(narrative='',observations_sha256=digest(''),input_disposition={
                    'status':'input_unavailable','record_sha256':'d'*64,'reason_code':'no_usable_observations','reason':'Invented review'})
            elif mutation=='unselected':
                value['shared_settings']['task_model_bindings']['not-selected']=deepcopy(self.binding)
                value['frozen']['shared_settings_sha256']=digest(value['shared_settings'])
            else:value['frozen']['baseline_table_sha256']='f'*64
            with self.subTest(mutation=mutation),self.assertRaises(ValueError):
                self.service.runner.prepare(value)
        self.assertEqual(self.calls,[])

    def test_source_validation_rejects_missing_guard_policy_drift_and_denial(self):
        pid=self.prepare()['plan']['sha256']
        with self.assertRaisesRegex(ValueError,'authenticated parameter-source'):
            self.service.validate_parameter_sources(pid,None)
        seen=[]
        def deny(descriptor):
            seen.append(descriptor)
            raise ValueError('Source screening denied')
        with self.assertRaisesRegex(ValueError,'screening denied'):
            self.service.validate_parameter_sources(pid,deny)
        self.assertEqual(len(seen),1)
        other=deepcopy(self.settings);other['source_policy_sha256']='c'*64
        mismatch=self.prepare(other)['plan']['sha256']
        with self.assertRaisesRegex(ValueError,'source policy'):
            self.service.validate_parameter_sources(mismatch,lambda d:self.fail('Wrong policy reached source guard'))
        self.assertEqual(self.calls,[]);self.assertEqual(self.f.learning.calls,0)

    def test_model_readiness_and_snapshot_mutation_fail_closed(self):
        for mutation in ('unreviewed','table_hash','evidence_identity'):
            value=deepcopy(self.settings);bound=value['task_model_bindings']['task-example']
            if mutation=='unreviewed':
                bound['model_contract']['readiness']['applicability']='unreviewed'
                bound['model_contract']=sealed({k:v for k,v in bound['model_contract'].items() if k!='sha256'}, 'sha256')
            elif mutation=='table_hash':bound['baseline_parameter_snapshot']['sha256']='f'*64
            else:bound['evidence_review_id']='f'*64
            with self.subTest(mutation=mutation),self.assertRaises((ValueError,FileNotFoundError)):
                self.prepare(value)
        self.assertEqual(self.calls,[])

    def test_full_partition_provenance_rejects_initial_counted_and_metadata_leaks(self):
        # Include an unselected test row: rejecting it cannot rely only on selected tasks.
        original_list=self.f.source.list_tasks
        self.f.source.list_tasks=lambda:original_list()+[{'task_id':'unselected','review_status':'unreviewed',
                                                         'source':{'ev_id':'unselected-test'}}]
        for mutation in ('initial_test','counted_test','unassigned_history','baseline_counted','background_event'):
            value=deepcopy(self.settings);value['task_scope']='reviewed_tasks_only';bound=value['task_model_bindings']['task-example']
            if mutation in ('initial_test','unassigned_history'):
                table=snapshot(c=self.f.model,source=context('unselected-test' if mutation=='initial_test' else 'unknown-training'))
                prefix='history'
            elif mutation in ('counted_test','baseline_counted'):
                prefix='history' if mutation=='counted_test' else 'baseline'
                previous=bound[prefix+'_parameter_snapshot']
                table=update_parameter_snapshot(previous,[event(previous,identifier='unselected-test' if mutation=='counted_test' else 'learn-event')],**update_args(previous))
            else:
                prefix='baseline';source=context();source['sources'][0]['event_id']='unselected-test'
                table=snapshot(c=self.f.model,source=source)
            bound[prefix+'_parameter_snapshot']=table
            bound[prefix+'_admitted_model']={'model':deepcopy(table['model']),'review':{'status':'reviewed','reviewer':'Fixture',
                'scope':'Test only','parameter_sources':['parameter-snapshot:'+table['sha256']]}}
            with self.subTest(mutation=mutation),self.assertRaisesRegex(ValueError,'historical events|event identities|learning events'):
                self.prepare(value)
        self.assertEqual(self.calls,[]);self.assertEqual(self.f.learning.calls,0)

    def test_guard_requires_matching_explicit_allowed_receipt(self):
        self.settings['screening_sha256']='e'*64
        pid=self.prepare()['plan']['sha256']
        for mutation in ('none','blocked','request','policy','screening'):
            def callback(d):
                if mutation=='none':return None
                result={'status':'allowed','prepared_request_sha256':d['sha256'],
                        'policy_sha256':'a'*64,'screening_sha256':'e'*64}
                result[{'blocked':'status','request':'prepared_request_sha256','policy':'policy_sha256','screening':'screening_sha256'}[mutation]]='bad'
                return result
            with self.subTest(mutation=mutation),self.assertRaisesRegex(ValueError,'allowed receipt'):
                self.service.validate_parameter_sources(pid,callback)
        receipt=lambda d:{'status':'allowed','prepared_request_sha256':d['sha256'],'policy_sha256':'a'*64,'screening_sha256':'e'*64}
        self.assertEqual(self.service.validate_parameter_sources(pid,receipt)['validated_snapshots'],2)

    def test_real_store_sanitized_task_rows_use_authenticated_membership_only(self):
        from v3.real_research import RealResearchStore
        from v3.study_service import StudyService
        directory=self.f.root/'metadata-only-package';directory.mkdir()
        # Production tasks.json deliberately has no source.ev_id and no text.
        tasks=[{'task_id':'other-task','event_date':'2000-01-01','candidate_sha256':'b'*64,
                'cause_available':True,'status':'review_required'}]
        membership=sealed({'events':[{'event_id':'learn-event','group':'learning'},
                                     {'event_id':'unselected-test','group':'test'}]},'manifest_sha256')
        files={}
        for name,value in [('tasks.json',tasks),('membership_candidate.json',membership)]:
            raw=json.dumps(value).encode();(directory/name).write_bytes(raw)
            files[name]=hashlib.sha256(raw).hexdigest()
        (directory/'manifest.json').write_text(json.dumps(sealed({'files':files},'manifest_sha256')))
        source=RealResearchStore(directory)
        self.assertNotIn('source',source.list_tasks()[0])
        StudyService._validate_task_parameter_boundaries(self.settings['task_model_bindings'],self.f.learning.plan,source)
        evil=deepcopy(self.settings['task_model_bindings'])
        table=snapshot(c=self.f.model,source=context('unselected-test'))
        evil['task-example']['history_parameter_snapshot']=table
        with self.assertRaisesRegex(ValueError,'learning events'):
            StudyService._validate_task_parameter_boundaries(evil,self.f.learning.plan,source)
        (directory/'membership_candidate.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'integrity'):
            StudyService._validate_task_parameter_boundaries(self.settings['task_model_bindings'],self.f.learning.plan,source)

    def test_empty_numerical_map_never_requires_event_identity_metadata(self):
        from v3.study_service import StudyService
        source=MagicMock()
        source.list_tasks.side_effect=AssertionError('No provenance work without a numerical table')
        StudyService._validate_task_parameter_boundaries({}, {}, source)
        source.list_tasks.assert_not_called()

    def test_settings_resolve_saved_aliases_and_do_not_approve(self):
        models=MagicMock();models.get_contract.return_value=self.f.model
        models.get_snapshot.side_effect=lambda identity:self.binding['baseline_parameter_snapshot'] if identity=='baseline' else self.binding['history_parameter_snapshot']
        models.get_admission.side_effect=lambda identity:{'package':self.binding[identity+'_admitted_model']}
        value=deepcopy(self.settings)
        value['task_model_bindings']['task-example']={'model_contract_id':'model','baseline_snapshot_id':'baseline','history_snapshot_id':'history',
            'baseline_admission_id':'baseline','history_admission_id':'history','evidence_review_id':self.f.record['sha256'],
            'applicability_review':deepcopy(self.binding['applicability_review'])}
        resolver=ExecutionSettingsStore(self.f.root/'settings',None,models)
        resolved=resolver._resolve(value)
        self.assertEqual(resolved['task_model_bindings'],self.settings['task_model_bindings'])
        value['task_model_bindings']['task-example'].pop('applicability_review')
        with self.assertRaises(ValueError):resolver._resolve(value)

if __name__=='__main__':unittest.main()
