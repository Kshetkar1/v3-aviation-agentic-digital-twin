import unittest
import test_history_wire_packing as fixtures

class MixedPreviewTests(unittest.TestCase):
    def test_stage_reaches_capacity_and_history_preview(self):
        class Provider(fixtures.WireProbe):
            def __init__(self):
                super().__init__(); self.previews=[]
            def request_body_for_stage(self, actor, stage, task):
                self.previews.append((actor,stage))
                return fixtures.independent_body(self.kind,actor,task)
            def request_body(self,*args):
                raise AssertionError("stage lost")
        p=Provider()
        helper=fixtures.HistoryWirePackingTests()
        helper.execute(provider=p)
        self.assertIn(("astra","specialist:general"),p.previews)
        self.assertTrue(all(stage.startswith("specialist:") for actor,stage in p.previews))
        self.assertGreater(len(p.previews),10)

if __name__ == '__main__': unittest.main()
