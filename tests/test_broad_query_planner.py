from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from v3.broad_query_planner import BroadQueryPlanner


class Provider:
    configuration = {'models':{'astra':{'model_id':'fixture-sol'}}}
    def __init__(self): self.tasks=[]
    def complete(self, actor, stage, task):
        self.tasks.append(task)
        return {'data':{'queries':['generic beam load principles']},'response':{'model':'fixture-sol'}}


class QueryPlannerTests(unittest.TestCase):
    def test_same_shared_context_reuses_plan_without_history_or_peer_answer(self):
        with TemporaryDirectory() as tmp:
            p=Provider(); q=BroadQueryPlanner(p,Path(tmp).resolve()/'plans')
            context={'task':{'question':'Explain'},'current_narrative':'Observed bending',
                     'historical_knowledge':'PRIVATE HISTORY','peer_answer':'PRIVATE PEER'}
            a=q('structures',{**context,'condition':'without_history'})
            self.assertIsNotNone(q.last_planning_receipt)
            b=q('structures',{**context,'condition':'with_history'})
            self.assertIsNone(q.last_planning_receipt)
            self.assertEqual(a,b);self.assertEqual(len(p.tasks),1)
            self.assertNotIn('PRIVATE',str(p.tasks))
            a.append('mutation');self.assertEqual(len(q('structures',context)),1)

    def test_same_occupied_path_blocks_before_provider_call(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()/'plans'
            first=BroadQueryPlanner(Provider(),root)
            first('structures',{'current_narrative':'Observed bending'})
            before={p.name:p.read_bytes() for p in root.glob('*.json')}
            provider=Provider();second=BroadQueryPlanner(provider,root)
            with self.assertRaisesRegex(ValueError,'already occupies'):
                second('structures',{'current_narrative':'Observed bending'})
            self.assertEqual(provider.tasks,[])
            self.assertEqual(before,{p.name:p.read_bytes() for p in root.glob('*.json')})

    def test_new_plan_directories_keep_prior_records_and_do_not_collide(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()/'plans'
            first=BroadQueryPlanner(Provider(),root/'old-plan')
            first('structures',{})
            old={p.name:p.read_bytes() for p in (root/'old-plan').glob('*.json')}
            provider=Provider();second=BroadQueryPlanner(provider,root/'new-plan')
            second('structures',{})
            self.assertEqual(len(provider.tasks),1)
            self.assertEqual(old,{p.name:p.read_bytes() for p in (root/'old-plan').glob('*.json')})

    def test_storage_failure_retains_just_completed_planner_receipt(self):
        with TemporaryDirectory() as tmp:
            provider=Provider()
            original_complete=provider.complete
            def complete(*args):
                packet=original_complete(*args)
                packet['response']['budget_receipt']={'reservation':{'fixture':'exact saved receipt'}}
                return packet
            provider.complete=complete
            planner=BroadQueryPlanner(provider,Path(tmp).resolve()/'plans')
            with patch('v3.broad_query_planner._write',side_effect=FileExistsError('fixture collision')):
                with self.assertRaises(FileExistsError):planner('structures',{})
            self.assertEqual(len(provider.tasks),1)
            self.assertEqual(planner.last_planning_receipt['response']['model'],'fixture-sol')
            self.assertEqual(planner.last_planning_receipt['response']['budget_receipt'],
                             {'reservation':{'fixture':'exact saved receipt'}})
            self.assertEqual(planner.cache,{})

    def test_changed_model_and_malformed_response_stop(self):
        with TemporaryDirectory() as tmp:
            p=Provider();p.configuration={'models':{'astra':{'model_id':'fixture-sol'}}}
            q=BroadQueryPlanner(p,Path(tmp).resolve()/'plans')
            p.configuration['models']['astra']['model_id']='changed'
            with self.assertRaises(ValueError): q('general',{})
            self.assertEqual(p.tasks,[])
