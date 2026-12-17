"""Transport history stays visible without relabeling old checkpoints."""
from copy import deepcopy
import unittest
from v3.model_contracts import digest
from v3.study_reports import _version


class TransportPresentationTests(unittest.TestCase):
    def setUp(self):
        self.plan={'plan_sha256':'a'*64}
        base={'plan_sha256':self.plan['plan_sha256'],'parent_version_id':None,
              'processed_report_ids':['report-one'],'report_receipt':{'report_id':'report-one'},
              'status':'completed','role_states':{},'limitations':['Invented fixture only.']}
        self.legacy={**base,'version_id':digest(base)}

    def test_prior_checkpoint_has_no_invented_transport(self):
        result=_version(self.legacy,self.plan)
        self.assertNotIn('transport_lineage',result)
        self.assertEqual(result['version_id'],self.legacy['version_id'])

    def test_explicit_later_transport_lineage_is_exported_without_mutation(self):
        record={'report_id':'report-two','admission_sha256':'b'*64,
                'role_receipt_sha256s':{'general':'c'*64}}
        base={k:deepcopy(v) for k,v in self.legacy.items() if k!='version_id'}
        base.update(parent_version_id=self.legacy['version_id'],processed_report_ids=['report-one','report-two'],
                    transport_lineage=[record])
        version={**base,'version_id':digest(base)}
        before=deepcopy(version)
        result=_version(version,self.plan)
        self.assertEqual(result['transport_lineage'],[record])
        self.assertEqual(result['parent_version_id'],self.legacy['version_id'])
        self.assertEqual(version,before)
