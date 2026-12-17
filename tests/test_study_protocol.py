import unittest
from v3.study_protocol import stage_schedule, StudyProtocolError

class StudyProtocolTests(unittest.TestCase):
    def test_whole_events_are_evenly_staged_in_chronological_order(self):
        reports=[{'report_id':str(n)+'b','event_date':f'2000-01-{n:02}', 'source':{'ev_id':str(n)}} for n in range(1,8)]
        reports.append({'report_id':'1a','event_date':'2000-01-01','source':{'ev_id':'1'}})
        schedule=stage_schedule(list(reversed(reports)))
        self.assertEqual([s['event_count'] for s in schedule],[2,2,1,1,1])
        self.assertEqual(schedule[0]['report_ids'],['1a','1b','2b'])
        self.assertEqual(schedule[-1]['cumulative_reports'],8)
    def test_duplicate_reports_and_conflicting_dates_are_rejected(self):
        r={'report_id':'a','event_date':'2000-01-01','source':{'ev_id':'e'}}
        with self.assertRaises(StudyProtocolError):stage_schedule([r,r])
        with self.assertRaises(StudyProtocolError):stage_schedule([r,{**r,'report_id':'b','event_date':'2000-01-02'}])

class EventHorizonTests(unittest.TestCase):
    def test_event_defined_study_horizon_requires_no_invented_seconds(self):
        from v3.studies import _request,StudyError
        request={'title':'Fixture','package_id':'a'*32,'task_type':'prognosis','question':'What happens next?',
                 'forecast_horizon':{'kind':'event','description':'remaining landing roll'}}
        self.assertEqual(_request(request)['forecast_horizon'],request['forecast_horizon'])
        with self.assertRaises(StudyError):
            _request({**request,'forecast_horizon':{'kind':'event','description':''}})
