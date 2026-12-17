from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import tempfile, unittest
from unittest.mock import patch

from tests.test_next_three_execution import AdmissionTests
from v3.model_contracts import digest
from v3.model_cost_benchmark import _write,_seal
from v3.third_case_recovery import ThirdCaseTrial, RecoverySearchGuard, recovery_allowance

class RecoveryAdmissionTests(unittest.TestCase):
    def setUp(self):
        base=AdmissionTests();base.setUp();self.addCleanup(base.tmp.cleanup)
        self.root=base.root;self.parent=deepcopy(base.m)
        self.parent['settings']['pilot_task_ids']=['0','1','2']
        self.pa=deepcopy(base.a);self.pa.update(baseline_committed_usd='10',baseline_call_count=2,
                                              original_limits={'max_usd':'8','max_calls':100,'max_seconds':1000})
        self.pa['manifest_sha256']=_seal(self.parent)['sha256']
        self.m=deepcopy(self.parent);self.m.update(kind='third_case_quote_recovery',selected_tasks=[self.parent['selected_tasks'][2]],
                                                selection_indices=[9])
        self.m['settings']['pilot_task_ids']=['2']
        self.m['quote_revision']={'method_id':'specialist_quote_limits_v1','code':self.m['code']['engine.py']}
        self.m['code']['third_case_recovery.py']=self.pin('third_case_recovery.py','module')
        self.m['parent_manifest']=self.record('parent-manifest.json',self.parent)
        self.m['parent_authorization']=self.record('parent-auth.json',self.pa)
        self.audit={'new_committed_usd':'1.172046958','new_entries':70,'search_credits_used':9,'current_call_count':72}
        self.m['parent_cost_audit']=self.record('audit.json',self.audit)
        self.m['parent_state']=self.record('state.json',{'status':'failed','task_index':2})
        self.m['previous_failure']=self.record('failed.json',{'status':'failed'})
        self.m['parent_pair_pins']=[]
        self.a=deepcopy(self.pa);self.a.update(kind='third_case_quote_recovery_authorization',
            max_incremental_usd='2.827953042',max_new_calls=130,max_search_credits=11,
            baseline_committed_usd='11.172046958',baseline_call_count=72,parent_authorization=self.m['parent_authorization'])
        self.mp=self.root/'recovery-manifest.json';self.ap=self.root/'recovery-auth.json'
        self.write()
    def pin(self,name,text):
        p=self.root/name;p.write_text(text)
        import hashlib
        return {'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
    def record(self,name,obj):
        return self.pin(name,__import__('json').dumps(_seal(obj)))
    def write(self):
        self.mp.write_text(__import__('json').dumps(_seal(self.m)));self.a['manifest_sha256']=_seal(self.m)['sha256'];self.ap.write_text(__import__('json').dumps(_seal(self.a)))
    def test_exact_remaining_authority_accepts(self):
        self.assertEqual(ThirdCaseTrial(self.mp,self.ap).auth['max_incremental_usd'],'2.827953042')
    def test_rounded_up_allowance_rejected(self):
        self.a['max_incremental_usd']='2.83';self.write()
        with self.assertRaises(ValueError):ThirdCaseTrial(self.mp,self.ap)
    def test_extra_search_credit_rejected(self):
        self.a['max_search_credits']=12;self.write()
        with self.assertRaises(ValueError):ThirdCaseTrial(self.mp,self.ap)
    def test_wrong_case_rejected(self):
        self.m['selected_tasks']=[self.parent['selected_tasks'][1]];self.write()
        with self.assertRaises(ValueError):ThirdCaseTrial(self.mp,self.ap)
    def test_unapproved_rejected(self):
        self.a['approved']=False;self.write()
        with self.assertRaises(ValueError):ThirdCaseTrial(self.mp,self.ap)
    def test_unrelated_dependency_change_rejected(self):
        self.m['code']['providers.py']=self.pin('other-provider.py','changed');self.write()
        with self.assertRaises(ValueError):ThirdCaseTrial(self.mp,self.ap)
    def test_learning_change_rejected(self):
        self.m['settings']['knowledge_version']='changed';self.write()
        with self.assertRaises(ValueError):ThirdCaseTrial(self.mp,self.ap)
    def test_parent_failure_mutation_rejected(self):
        t=ThirdCaseTrial(self.mp,self.ap);Path(self.m['previous_failure']['path']).write_text('{}')
        with self.assertRaises(ValueError):t.check_static()
    def test_next_call_bound_respects_remaining_not_four(self):
        t=ThirdCaseTrial(self.mp,self.ap)
        class Budget:
            def status(self):return {'accounting':{'committed_usd':'13.99'},'reserved_calls':73}
        body={'x':'fixture'}
        with patch('v3.sol_pilot_execution.BoundedTrial.check',return_value=Budget().status()), \
             patch('v3.third_case_recovery._request_binding',return_value={'model':'m','input_byte_bound':1,'output_token_bound':1}), \
             patch('v3.third_case_recovery._price_amount',return_value=Decimal('0.02')):
            with self.assertRaises(ValueError):t.check(Budget(),next_body=body,pricing={'rates':[{'model_id':'m'}]})
    def test_new_call_count_preserves_parent_200(self):
        t=ThirdCaseTrial(self.mp,self.ap)
        state={'accounting':{'committed_usd':'12'},'reserved_calls':203}
        with patch('v3.sol_pilot_execution.BoundedTrial.check',return_value=state):
            with self.assertRaises(ValueError):t.check(object())

class RecoveryAllowanceTests(unittest.TestCase):
    def test_lower_limit_and_original_limits_restored_on_exception(self):
        from contextlib import nullcontext
        class Budget:
            def __init__(self):self.saved={'max_usd':'8','max_calls':100,'max_seconds':1000,'started_at':None}
            def _process_lock(self):return nullcontext()
            def _read(self):return deepcopy(self.saved)
            def _write(self,d):self.saved=deepcopy(d)
        b=Budget();a={'original_limits':deepcopy(b.saved),'baseline_committed_usd':'11.172046958',
            'max_incremental_usd':'2.827953042','baseline_call_count':72,'max_new_calls':130}
        a['original_limits'].pop('started_at')
        with self.assertRaises(RuntimeError):
            with recovery_allowance(b,a):
                self.assertEqual(b.saved['max_usd'],'14.000000000');self.assertEqual(b.saved['max_calls'],202)
                raise RuntimeError('test')
        self.assertEqual(b.saved['max_usd'],'8');self.assertEqual(b.saved['max_calls'],100)

class RecoveryWiringTests(unittest.TestCase):
    def test_recovery_passes_stricter_hooks_and_unique_root(self):
        from types import SimpleNamespace
        from v3.third_case_recovery import run_recovery_phase
        trial=SimpleNamespace(manifest={'runtime_root':'/tmp/fictional-runtime'},
                              auth={'max_search_credits':11})
        with patch('v3.third_case_recovery.ThirdCaseTrial',return_value=trial) as admission, \
             patch('v3.third_case_recovery.run_prepared_phase',return_value={'status':'saved'}) as phase:
            self.assertEqual(run_recovery_phase('manifest','auth',port=9911),{'status':'saved'})
        admission.assert_called_once_with('manifest','auth')
        phase.assert_called_once_with(trial,Path('/tmp/fictional-runtime/full_study_prep/third-case-quote-recovery-v1/live'),
            port=9911,allowance_factory=recovery_allowance,guard_factory=RecoverySearchGuard,max_search_credits=11)
    def test_rejected_authorization_never_reaches_phase(self):
        from v3.third_case_recovery import run_recovery_phase
        with patch('v3.third_case_recovery.ThirdCaseTrial',side_effect=ValueError('not authorized')), \
             patch('v3.third_case_recovery.run_prepared_phase') as phase:
            with self.assertRaises(ValueError):run_recovery_phase('manifest','auth')
        phase.assert_not_called()

if __name__=='__main__':unittest.main()
