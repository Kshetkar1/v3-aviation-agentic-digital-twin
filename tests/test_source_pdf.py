import copy
import io
import json
import math
import os
from pathlib import Path
import platform
import tempfile
import unittest
from unittest.mock import patch

from v3 import source_pdf as pdf


def rows(text='Sample engineering information', confidence=.99):
    return [{'kind':'header','pages':1,'document_pages':1,'page_numbers':[1],'scope':'whole_document','screening_metadata':'Invented metadata and form value'},
            {'kind':'page','page':1,'native':text,'ocr':text,'ocr_regions':[{'text':text,'confidence':confidence,'box':[.1,.1,.5,.1]}], 'pixels':100,'annotations':[{'value':'Invented field value'}]},
            {'kind':'complete','pages':1,'pixels':100,'text_bytes':len(text.encode())*2}]


class PDFProtocolTests(unittest.TestCase):
    def test_output_keeps_native_ocr_and_metadata_separate_and_auditable(self):
        result=pdf._assemble(rows(), {'worker_sha256':'a'*64}, {}, b'%PDF-\n%%EOF')
        self.assertTrue(result['coverage']['release_eligible'])
        self.assertFalse(result['coverage']['complete'])
        self.assertIn('Invented metadata',result['screening_text'])
        self.assertIn('Invented field value',result['screening_text'])
        self.assertIn('Rendered-page OCR',result['visible_text'])
        self.assertEqual(result['coverage']['empty_ocr_page_count'],0)
        self.assertEqual(result['receipt']['document_sha256'],pdf._digest(b'%PDF-\n%%EOF'))
        self.assertEqual(result['receipt']['worker_sha256'],'a'*64)
        self.assertNotIn('source_sha256',result['receipt'])

    def test_low_confidence_same_page_phrase_is_only_diagnostic(self):
        approved=pdf._assemble(rows(confidence=.1),{}, {},b'x')
        self.assertFalse(approved['coverage']['release_eligible'])
        self.assertEqual(approved['coverage']['resolved_low_confidence_regions'],0)
        self.assertEqual(approved['coverage']['same_page_native_matches_diagnostic'],1)
        bad=rows(confidence=.1);bad[1]['native']='A different sentence';bad[2]['text_bytes']=len(bad[1]['native'].encode())+len(bad[1]['ocr'].encode())
        rejected=pdf._assemble(bad,{}, {},b'x')
        self.assertFalse(rejected['coverage']['release_eligible'])
        self.assertEqual(rejected['coverage']['unresolved_low_confidence_regions'],1)
        self.assertIn('Sample engineering information',rejected['screening_text'])

    def test_empty_ocr_is_not_silently_complete(self):
        data=rows();data[1]['ocr']='';data[1]['ocr_regions']=[];data[2]['text_bytes']=len(data[1]['native'].encode())
        result=pdf._assemble(data,{}, {},b'x')
        self.assertFalse(result['coverage']['release_eligible'])
        self.assertEqual(result['coverage']['empty_ocr_page_count'],1)

    def test_protocol_rejects_missing_duplicate_late_and_unknown_records(self):
        variants=[rows()[:-1],rows()+[{'kind':'error','reason':'bad'}],rows()+[rows()[-1]],rows()+[{'kind':'unrecognized'}],list(reversed(rows()))]
        duplicate=rows();duplicate.insert(2,duplicate[1]);variants.append(duplicate)
        for variant in variants:
            with self.subTest(variant=variant),self.assertRaises(pdf.PDFExtractionError):
                pdf._assemble(variant,{}, {},b'x')
        for value in [True,float('nan'),float('inf'),-.1,1.2]:
            data=rows();data[1]['ocr_regions'][0]['confidence']=value
            with self.assertRaises(pdf.PDFExtractionError):pdf._assemble(data,{}, {},b'x')

    def test_numeric_and_region_protocol_is_strict(self):
        variants=[]
        for key,value in [('page',True),('pixels',-1),('pixels',True)]:
            data=rows();data[1][key]=value;variants.append(data)
        data=rows();data[1]['ocr_regions']=[];variants.append(data)
        data=rows();data[1]['ocr_regions'][0]['box']=[0,0,-1,1];variants.append(data)
        data=rows();data[-1]['text_bytes']+=1;variants.append(data)
        data=rows();data[-1]['pixels']+=1;variants.append(data)
        for data in variants:
            with self.assertRaises(pdf.PDFExtractionError):pdf._assemble(data,{}, {},b'x')

    def test_selected_page_identity_and_invalid_requests(self):
        data=rows();data[0].update(document_pages=3,page_numbers=[2],scope='selected_pages');data[1]['page']=2
        result=pdf._assemble(data,{}, {},b'x',[2])
        self.assertEqual(result['coverage']['document_pages'],3)
        self.assertEqual(result['coverage']['page_numbers'],[2])
        self.assertEqual(result['coverage']['unselected_pages_omitted'],2)
        with self.assertRaises(pdf.PDFExtractionError):pdf._assemble(data,{}, {},b'x',[1])
        with patch.object(pdf,'_worker') as worker:
            for bad in [[],[0],[151],[True],[2,1],[1,1],'1', [1.0]]:
                with self.assertRaisesRegex(pdf.PDFExtractionError,'pdf_invalid_pages'):
                    pdf.extract_pdf(b'%PDF-\n%%EOF',max_bytes=100,timeout_seconds=1,pages=bad)
            worker.assert_not_called()

    def test_invalid_parameters_and_cancel_never_build_or_parse(self):
        with patch.object(pdf,'_worker') as worker:
            for body,max_bytes,timeout in [(b'x',10,2),(b'%PDF-\n%%EOF',True,2),(b'%PDF-\n%%EOF',20,float('nan')),(b'%PDF-\n%%EOF',20,True)]:
                with self.assertRaises(pdf.PDFExtractionError):pdf.extract_pdf(body,max_bytes=max_bytes,timeout_seconds=timeout)
            with self.assertRaisesRegex(pdf.PDFExtractionError,'pdf_cancelled'):
                pdf.extract_pdf(b'%PDF-\n%%EOF',max_bytes=20,timeout_seconds=2,cancelled=lambda:True)
            worker.assert_not_called()

    def test_no_unsupported_platform_fallback(self):
        with patch.object(pdf.platform,'system',return_value='Linux'):
            with self.assertRaisesRegex(pdf.PDFExtractionError,'pdf_extractor_unavailable'):pdf._worker()

    def test_symlink_storage_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'actual').mkdir();(root/'alias').symlink_to(root/'actual',target_is_directory=True)
            with self.assertRaisesRegex(pdf.PDFExtractionError,'storage_unsafe'):pdf._safe(root/'alias'/'child')

    def test_scrubbed_environment_and_no_network_profile(self):
        env=pdf._environment('/private/tmp/pdf-test')
        self.assertEqual(set(env),{'PATH','HOME','TMPDIR','LANG','LC_ALL'})
        profile=pdf._profile('/fixed/worker','/fixed/request')
        self.assertIn('(deny default)',profile)
        self.assertIn('(deny network*)',profile)
        self.assertNotIn('(subpath "/Users")',profile)


@unittest.skipUnless(platform.system()=='Darwin' and Path('/usr/bin/clang').exists(),'macOS local native worker')
class NativePDFTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.storage = tempfile.TemporaryDirectory()
        cls.cache_patch = patch.object(pdf, 'CACHE_ROOT', Path(cls.storage.name))
        cls.cache_patch.start()
        cls.addClassCleanup(cls.cache_patch.stop)
        cls.addClassCleanup(cls.storage.cleanup)

    @staticmethod
    def fixture(kind):
        try:
            from pypdf import PdfWriter
        except ImportError:raise unittest.SkipTest('pypdf fixture dependency unavailable')
        writer=PdfWriter();writer.add_blank_page(width=612,height=792)
        if kind=='encrypted':writer.encrypt('invented-only')
        if kind=='javascript':writer.add_js('app.alert("invented")')
        if kind=='attachment':writer.add_attachment('invented.txt',b'invented')
        buffer=io.BytesIO();writer.write(buffer);return buffer.getvalue()

    def test_encrypted_actions_and_attachments_fail_inside_native_worker(self):
        for kind,reason in [('encrypted','pdf_encrypted'),('javascript','pdf_active_content'),('attachment','pdf_active_content')]:
            with self.subTest(kind=kind),self.assertRaisesRegex(pdf.PDFExtractionError,reason):
                pdf.extract_pdf(self.fixture(kind),timeout_seconds=15,max_bytes=1000000)

    def test_image_only_text_is_locally_recovered_and_metadata_screened(self):
        try:
            from PIL import Image,ImageDraw,ImageFont
            from pypdf import PdfReader,PdfWriter
        except ImportError:raise unittest.SkipTest('image fixture dependencies unavailable')
        image=Image.new('RGB',(1200,1600),'white');draw=ImageDraw.Draw(image)
        font=ImageFont.truetype('/System/Library/Fonts/Supplemental/Arial.ttf',44)
        draw.text((70,100),'INVENTED ENGINEERING CONTROL 7319',font=font,fill='black')
        buffer=io.BytesIO();image.save(buffer,'PDF',resolution=150)
        writer=PdfWriter();writer.append(PdfReader(io.BytesIO(buffer.getvalue())))
        writer.add_metadata({'/Subject':'Invented private marker must be screened'})
        result=io.BytesIO();writer.write(result)
        extracted=pdf.extract_pdf(result.getvalue(),timeout_seconds=20,max_bytes=1000000)
        self.assertIn('7319',extracted['visible_text'])
        self.assertIn('Invented private marker must be screened',extracted['screening_text'])
        self.assertEqual(extracted['coverage']['pages_processed'],1)
        self.assertTrue(extracted['coverage']['extraction_complete'])

    @staticmethod
    def two_page_fixture(active_second=False):
        from pypdf import PdfWriter
        from pypdf.generic import ArrayObject,DictionaryObject,NameObject,NumberObject,TextStringObject,DecodedStreamObject
        writer=PdfWriter()
        for text in ['PUBLIC ENGINEERING REFERENCE PAGE ONE','PROTECTED INVENTED MARKER PAGE TWO']:
            page=writer.add_blank_page(width=612,height=792)
            font=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
            page[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):writer._add_object(font)})})
            stream=DecodedStreamObject();stream.set_data(('BT /F1 18 Tf 40 700 Td ('+text+') Tj ET').encode())
            page[NameObject('/Contents')]=writer._add_object(stream)
        annotation=DictionaryObject({NameObject('/Type'):NameObject('/Annot'),NameObject('/Subtype'):NameObject('/Text'),NameObject('/Rect'):ArrayObject([NumberObject(20),NumberObject(20),NumberObject(40),NumberObject(40)]),NameObject('/Contents'):TextStringObject('SELECTED PAGE ANNOTATION MARKER')})
        writer.pages[0][NameObject('/Annots')]=ArrayObject([writer._add_object(annotation)])
        if active_second:
            action=DictionaryObject({NameObject('/S'):NameObject('/JavaScript'),NameObject('/JS'):TextStringObject('app.alert("invented")')})
            annotation=DictionaryObject({NameObject('/Type'):NameObject('/Annot'),NameObject('/Subtype'):NameObject('/Link'),NameObject('/Rect'):ArrayObject([NumberObject(20),NumberObject(20),NumberObject(40),NumberObject(40)]),NameObject('/A'):writer._add_object(action)})
            writer.pages[1][NameObject('/Annots')]=ArrayObject([writer._add_object(annotation)])
        writer.add_metadata({'/Subject':'GLOBAL METADATA MARKER'})
        output=io.BytesIO();writer.write(output);return output.getvalue()

    def test_selected_page_excludes_unselected_content_preserves_metadata(self):
        body=self.two_page_fixture()
        result=pdf.extract_pdf(body,timeout_seconds=20,max_bytes=1000000,pages=[1])
        self.assertIn('PUBLIC ENGINEERING REFERENCE PAGE ONE',result['screening_text'])
        self.assertNotIn('PROTECTED INVENTED MARKER',result['screening_text'])
        self.assertIn('GLOBAL METADATA MARKER',result['screening_text'])
        self.assertIn('SELECTED PAGE ANNOTATION MARKER',result['screening_text'])
        self.assertEqual(result['receipt']['page_numbers'],[1])
        self.assertEqual(result['receipt']['document_pages'],2)
        selected=pdf.extract_pdf(body,timeout_seconds=20,max_bytes=1000000,pages=[2])
        self.assertIn('PROTECTED INVENTED MARKER',selected['screening_text'])
        self.assertNotIn('PUBLIC ENGINEERING REFERENCE PAGE ONE',selected['screening_text'])

    def test_selected_page_still_rejects_unselected_active_content(self):
        with self.assertRaisesRegex(pdf.PDFExtractionError,'pdf_active_content'):
            pdf.extract_pdf(self.two_page_fixture(active_second=True),timeout_seconds=15,max_bytes=1000000,pages=[1])
        with self.assertRaisesRegex(pdf.PDFExtractionError,'pdf_invalid_pages'):
            pdf.extract_pdf(self.two_page_fixture(),timeout_seconds=15,max_bytes=1000000,pages=[3])

    def test_native_page_and_decompression_limits(self):
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, NameObject
        writer=PdfWriter()
        writer.add_blank_page(width=100000,height=100000)
        output=io.BytesIO();writer.write(output)
        with self.assertRaisesRegex(pdf.PDFExtractionError,'pdf_capacity_limit'):
            pdf.extract_pdf(output.getvalue(),timeout_seconds=15,max_bytes=1000000)
        writer=PdfWriter();page=writer.add_blank_page(width=612,height=792)
        stream=DecodedStreamObject();stream.set_data(b'q\n'*4_100_001)
        page[NameObject('/Contents')]=writer._add_object(stream.flate_encode())
        output=io.BytesIO();writer.write(output)
        with self.assertRaisesRegex(pdf.PDFExtractionError,'pdf_capacity_limit'):
            pdf.extract_pdf(output.getvalue(),timeout_seconds=15,max_bytes=1000000)

    def test_worker_cache_integrity_rechecked(self):
        worker,_=pdf._worker()
        manifest=worker.parent/'manifest.json';original=manifest.read_bytes()
        try:
            os.chmod(manifest,0o600);manifest.write_text('{}')
            with self.assertRaisesRegex(pdf.PDFExtractionError,'pdf_worker_integrity_failed'):pdf._worker()
        finally:
            manifest.write_bytes(original);os.chmod(manifest,0o400)

    def test_native_timeout_kills_partial_result(self):
        with self.assertRaisesRegex(pdf.PDFExtractionError,'pdf_timeout'):
            pdf.extract_pdf(self.fixture('blank'),timeout_seconds=.1,max_bytes=1000000)

class PDFContainmentTests(unittest.TestCase):
    def test_execution_lock_timeout_does_not_launch_another_worker(self):
        import fcntl
        with tempfile.TemporaryDirectory() as temp, patch.object(pdf,'CACHE_ROOT',Path(temp)), patch.object(pdf,'_worker',return_value=(Path('/fixed/worker'),{})), patch.object(pdf,'_run') as run:
            with open(Path(temp)/'execution.lock','a+b') as held:
                fcntl.flock(held,fcntl.LOCK_EX|fcntl.LOCK_NB)
                with self.assertRaisesRegex(pdf.PDFExtractionError,'pdf_timeout'):
                    pdf.extract_pdf(b'%PDF-\n%%EOF',max_bytes=100,timeout_seconds=.1)
                run.assert_not_called()

    def test_execution_lock_wait_can_be_cancelled(self):
        import fcntl
        checks=[False,False,True]
        with tempfile.TemporaryDirectory() as temp, patch.object(pdf,'CACHE_ROOT',Path(temp)), patch.object(pdf,'_worker',return_value=(Path('/fixed/worker'),{})), patch.object(pdf,'_run') as run:
            with open(Path(temp)/'execution.lock','a+b') as held:
                fcntl.flock(held,fcntl.LOCK_EX|fcntl.LOCK_NB)
                with self.assertRaisesRegex(pdf.PDFExtractionError,'pdf_cancelled'):
                    pdf.extract_pdf(b'%PDF-\n%%EOF',max_bytes=100,timeout_seconds=2,cancelled=lambda:checks.pop(0))
                run.assert_not_called()

    def test_failed_exit_and_malformed_output_never_return_partial_text(self):
        class Process:
            pid=99999
            def __init__(self,code):self.returncode=code
            def poll(self):return self.returncode
            def wait(self):return self.returncode
        variants=[(b'{malformed}\n',0),(b'\n'.join(json.dumps(r).encode() for r in rows()),1),(json.dumps({'kind':'error','reason':'/secret/private-path'}).encode(),0)]
        with tempfile.TemporaryDirectory() as temp,patch.object(pdf,'CACHE_ROOT',Path(temp)):
            for payload,code in variants:
                def fake(*args,**kwargs):
                    kwargs['stdout'].write(payload);kwargs['stdout'].flush();return Process(code)
                with self.subTest(code=code),patch.object(pdf.subprocess,'Popen',side_effect=fake):
                    with self.assertRaises(pdf.PDFExtractionError) as result:pdf._run(Path('/fixed/worker'),b'%PDF-\n%%EOF',2,None)
                    self.assertNotIn('secret',str(result.exception))

    @unittest.skipUnless(platform.system()=='Darwin','macOS sandbox')
    def test_final_profile_denies_unrelated_file_and_network(self):
        import subprocess
        worker,_=pdf._worker()
        with tempfile.TemporaryDirectory(dir=pdf.CACHE_ROOT) as allowed,tempfile.TemporaryDirectory() as unrelated:
            source=Path(unrelated)/'private.txt';source.write_text('invented private marker')
            profile=pdf._profile(worker,Path(allowed))
            result=subprocess.run(['/usr/bin/sandbox-exec','-p',profile,'/bin/cat',str(source)],capture_output=True,timeout=5)
            self.assertNotEqual(result.returncode,0)
            self.assertNotIn(b'invented private marker',result.stdout)
            result=subprocess.run(['/usr/bin/sandbox-exec','-p',profile,'/usr/bin/curl','--disable','--max-time','1','http://127.0.0.1:9/'],capture_output=True,timeout=5)
            self.assertNotEqual(result.returncode,0)
            self.assertEqual(result.stdout,b'')
