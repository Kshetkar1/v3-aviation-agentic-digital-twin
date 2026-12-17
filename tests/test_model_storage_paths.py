"""Model runtime path boundaries, using only temporary invented fixtures."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from v3.model_service import ModelService
from v3.parameters import ParameterStore, ParameterError, build_parameter_snapshot, parameter_questions, _safe_runtime_path
from tests.test_model_parameters import contract, context


class ModelStoragePathTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.outside=self.root/'outside';self.outside.mkdir()

    def snapshot(self):
        c,ctx=contract(),context()
        estimates={q['question_id']:{'probability':.25,'request':{},'response':{}}
                   for q in parameter_questions(c,ctx)}
        return build_parameter_snapshot(c,ctx,estimates)

    def test_normal_system_temp_alias_is_canonical_and_usable(self):
        # On macOS the un-resolved tempfile path can begin /var/folders.
        raw=Path(self.temp.name)/'normal'
        service=ModelService(raw)
        saved=service.save_contract(contract())
        self.assertEqual(service.get_contract(saved['sha256']),saved)
        self.assertEqual(_safe_runtime_path(raw),raw.resolve())

    def test_root_and_ancestor_links_are_rejected(self):
        link=self.root/'redirect';link.symlink_to(self.outside,target_is_directory=True)
        for target in (link,link/'nested'):
            with self.assertRaises(ParameterError):ModelService(target)
            with self.assertRaises(ParameterError):ParameterStore(target)
        self.assertEqual(list(self.outside.iterdir()),[])

    def test_model_kind_target_and_lock_links_cannot_escape(self):
        service=ModelService(self.root/'models')
        service.root.mkdir()
        (service.root/'contracts').symlink_to(self.outside,target_is_directory=True)
        with self.assertRaises(ParameterError):service.save_contract(contract())
        with self.assertRaises(ParameterError):service.catalog()
        with self.assertRaises(ParameterError):service.get_contract('0'*64)
        (service.root/'contracts').unlink()
        saved=service.save_contract(contract())
        path=service.root/'contracts'/(saved['sha256']+'.json')
        original=path.read_text();path.unlink()
        external=self.outside/'contract.json';external.write_text(original)
        path.symlink_to(external)
        with self.assertRaises(ParameterError):service.get_contract(saved['sha256'])
        with self.assertRaises(ParameterError):service.save_contract(contract())
        path.unlink();path.write_text(original)
        prepared=service.prepare(saved['sha256'],context())
        (service.root/'locks').symlink_to(self.outside,target_is_directory=True)
        provider=Mock()
        with self.assertRaises(ParameterError):service.elicit(prepared['sha256'],provider)
        provider.binary_probability.assert_not_called()
        self.assertEqual(external.read_text(),original)
        self.assertEqual(list(self.outside.iterdir()),[external])

    def test_parameter_root_replacement_and_target_links_are_rejected(self):
        store=ParameterStore(self.root/'snapshots')
        snapshot=self.snapshot();store.save(snapshot)
        path=store.root/(snapshot['sha256']+'.json')
        original=path.read_text();path.unlink()
        external=self.outside/'snapshot.json';external.write_text(original)
        path.symlink_to(external)
        with self.assertRaises(ParameterError):store.load(snapshot['sha256'])
        with self.assertRaises(ParameterError):store.save(snapshot)
        path.unlink();store.root.rmdir();store.root.symlink_to(self.outside,target_is_directory=True)
        with self.assertRaises(ParameterError):store.load(snapshot['sha256'])
        with self.assertRaises(ParameterError):store.save(snapshot)
        self.assertEqual(external.read_text(),original)

    def test_internal_record_type_and_identity_do_not_allow_traversal(self):
        service=ModelService(self.root/'models')
        for kind in ('../outside','contracts/../../outside','/tmp','contracts\\other'):
            with self.assertRaises(ParameterError):service._write(kind,'0'*64,{'fixture':True})
        with self.assertRaises(ParameterError):service._write('contracts','../outside',{})
        self.assertEqual(list(self.outside.iterdir()),[])


if __name__=='__main__':unittest.main()
