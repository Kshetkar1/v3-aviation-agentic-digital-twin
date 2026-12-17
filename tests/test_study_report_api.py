import http.client,threading,unittest
from unittest.mock import patch
import server
from types import SimpleNamespace
from v3.model_service import ModelService
from tests import test_study_learning as fixtures
from v3.paired_evaluation import PairedEvaluationStore

class StudyReportAPITests(unittest.TestCase):
    setUp=fixtures.StudyLearningTests.setUp
    def test_report_and_json_export_are_read_only_and_answer_blind(self):
        pairs=PairedEvaluationStore(self.root/'pairs')
        execution=SimpleNamespace(io=ModelService(self.root/'execution'))
        with patch.object(server,'study_service',return_value=execution),patch.object(server,'study_store',return_value=self.studies),patch.object(server,'study_learning_store',return_value=self.store),patch.object(server,'paired_evaluation_store',return_value=pairs),patch.object(server,'study_readiness',return_value={'study_id':self.study['study_id'],'gates':[],'final_test_ready':False}),patch('v3.providers.LiveProviders',side_effect=AssertionError('No provider for export')):
            httpd=server.make_server(0);worker=threading.Thread(target=httpd.serve_forever,daemon=True);worker.start()
            try:
                for part in ['combined','p1','p2','p3','p4','evidence']:
                    connection=http.client.HTTPConnection('127.0.0.1',httpd.server_port)
                    connection.request('GET','/api/studies/'+self.study['study_id']+'/reports/'+part)
                    response=connection.getresponse();body=response.read();connection.close()
                    self.assertEqual(response.status,200,body[:200])
                    self.assertNotIn(b'PRIVATE_TEST_CAUSE',body)
                    if part!='evidence':self.assertIn(b'<!doctype html>',body)
            finally:httpd.shutdown();httpd.server_close();worker.join()
