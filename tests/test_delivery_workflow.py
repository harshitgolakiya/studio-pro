import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from campaign_checks import check_delivery, delivery_rules
from campaign_exports import run_campaign
from campaign_plan import describe_plan


class DeliveryWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'logo.png'
        Image.new('RGBA', (100, 80), (20, 90, 180, 100)).save(self.source)
        self.profile = {'project': 'Launch', 'brief': 'Keep logo transparency for the website.',
                        'preset': 'Web images', 'settings': {},
                        'delivery_rules': {'max_file_mb': 0, 'max_total_mb': .000001, 'enforce_limits': True}}

    def test_budget_blocks_zip_and_resume_preserves_verified_outputs(self):
        result = run_campaign(self.profile, [self.source], self.root, True)
        self.assertFalse(result.ok)
        receipt = Path(result.details['receipt'])
        data = json.loads(receipt.read_text())
        self.assertNotIn('archive', data)
        self.assertEqual(data['jobs'][0]['status'], 'completed')
        self.assertIn('delivery budget', str(check_delivery(receipt)))
        with patch('agency_projects.run_project') as convert:
            again = run_campaign({}, [], self.root, retry_receipt=receipt)
        convert.assert_not_called()
        self.assertFalse(again.ok)
        self.assertEqual(data['jobs'][0]['output_sha256'], json.loads(receipt.read_text())['jobs'][0]['output_sha256'])

    def test_alpha_loss_detected_even_with_valid_hash(self):
        result = run_campaign({**self.profile, 'delivery_rules': {}}, [self.source], self.root, False)
        self.assertTrue(result.ok, result.details)
        receipt = Path(result.details['receipt'])
        data = json.loads(receipt.read_text())
        job = data['jobs'][0]
        output = receipt.parent / job['relative_output']
        with Image.open(output) as image:
            self.assertEqual(image.size, (100, 80), 'Web preset must not apply an implicit 75% scale')
            image.convert('RGB').save(output, 'WEBP')
        job['output_sha256'] = hashlib.sha256(output.read_bytes()).hexdigest()
        receipt.write_text(json.dumps(data))
        report = check_delivery(receipt)
        self.assertGreater(report['errors'], 0)
        self.assertIn('transparency was flattened', str(report))

    def test_source_change_during_conversion_never_marks_output_completed(self):
        from agency_projects import run_project
        def changing(*args, **kwargs):
            result = run_project(*args, **kwargs)
            Image.new('RGB', (70, 50), 'red').save(self.source)
            return result
        with patch('agency_projects.run_project', side_effect=changing):
            result = run_campaign(self.profile, [self.source], self.root, False)
        self.assertFalse(result.ok)
        self.assertEqual(result.details['exported'], 0)
        self.assertIn('changed during processing', result.details['failures'][0]['error'])

    def test_plan_and_reusable_profile_retain_brief_and_budget(self):
        from agency_templates import save_template, load_template, instantiate_template
        template = load_template(save_template('Web launch', self.profile, directory=self.root))
        profile = instantiate_template(template, 'Next launch')
        self.assertEqual(profile['brief'], self.profile['brief'])
        plan = describe_plan(profile, [self.source])
        self.assertIn('1 exports', plan)
        self.assertIn(profile['brief'], plan)
        self.assertIn('Size limits block packaging', plan)
        self.assertIn('web-images/', plan)

    def test_invalid_budget_and_enforcement_rejected(self):
        for value in (-1, float('nan'), float('inf'), True, '15'):
            with self.assertRaises(ValueError):
                delivery_rules({'delivery_rules': {'max_total_mb': value}})
        with self.assertRaises(ValueError):
            delivery_rules({'delivery_rules': {'enforce_limits': 'yes'}})

    def test_missing_audio_and_truncated_video_block_delivery(self):
        folder = self.root / 'media'
        folder.mkdir()
        source = self.root / 'clip.mov'
        source.write_bytes(b'source')
        output = folder / 'clip.mp4'
        output.write_bytes(b'output')
        receipt = folder / 'campaign-receipt.json'
        receipt.write_text(json.dumps({'version': 1, 'profile': {'project': 'Video', 'preset': 'Video delivery'},
            'jobs': [{'source': str(source), 'preset': 'Video delivery', 'status': 'completed',
                      'relative_output': output.name, 'output_sha256': hashlib.sha256(output.read_bytes()).hexdigest()}]}))
        encoded = {'streams': [{'codec_type': 'video'}], 'format': {'format_name': 'mov,mp4', 'duration': '5'}}
        original = {'streams': [{'codec_type': 'video'}, {'codec_type': 'audio'}],
                    'format': {'format_name': 'mov', 'duration': '10'}}
        with patch('media_engine.get_ffprobe_path', return_value='ffprobe'), \
             patch('campaign_checks.run_engine', side_effect=[json.dumps(encoded), json.dumps(original)]):
            report = check_delivery(receipt)
        self.assertEqual(report['errors'], 2)
        self.assertIn('no audio stream', str(report))
        self.assertIn('truncation', str(report))

    def test_rebuild_reuses_unchanged_outputs_and_preserves_previous_campaign(self):
        from agency_projects import run_project
        second = self.root / 'photo.png'
        Image.new('RGB', (100, 100), 'navy').save(second)
        profile = {**self.profile, 'delivery_rules': {}}
        original = run_campaign(profile, [self.source, second], self.root, False)
        receipt = Path(original.details['receipt'])
        before = receipt.read_bytes()
        Image.new('RGB', (100, 100), 'red').save(second)
        with patch('agency_projects.run_project', wraps=run_project) as convert:
            rebuilt = run_campaign(profile, [self.source, second], self.root, False, rebuild_receipt=receipt)
        self.assertTrue(rebuilt.ok, rebuilt.details)
        self.assertEqual(convert.call_count, 1)
        self.assertEqual(receipt.read_bytes(), before)
        self.assertNotEqual(rebuilt.details['receipt'], str(receipt))
        jobs = json.loads(Path(rebuilt.details['receipt']).read_text())['jobs']
        self.assertTrue(jobs[0]['reused'])
        self.assertNotIn('reused', jobs[1])
        # A changed recipe invalidates every output even if source bytes match.
        with patch('agency_projects.run_project', wraps=run_project) as convert:
            changed = run_campaign({**profile, 'settings': {'grayscale': True}},
                [self.source, second], self.root, False, rebuild_receipt=rebuilt.details['receipt'])
        self.assertTrue(changed.ok, changed.details)
        self.assertEqual(convert.call_count, 2)

    def test_cancelled_rebuild_retains_a_resumable_receipt(self):
        profile = {**self.profile, 'delivery_rules': {}}
        original = run_campaign(profile, [self.source], self.root, False)
        result = run_campaign(profile, [self.source], self.root, False,
                              rebuild_receipt=original.details['receipt'], cancel_check=lambda: True)
        self.assertFalse(result.ok)
        self.assertEqual(result.details['status'], 'cancelled')
        resumed = run_campaign({}, [], self.root, retry_receipt=result.details['receipt'])
        self.assertTrue(resumed.ok, resumed.details)

    def test_rebuild_regenerates_tampered_previous_output(self):
        from agency_projects import run_project
        profile = {**self.profile, 'delivery_rules': {}}
        original = run_campaign(profile, [self.source], self.root, False)
        receipt = Path(original.details['receipt'])
        data = json.loads(receipt.read_text())
        output = receipt.parent / data['jobs'][0]['relative_output']
        output.write_bytes(b'tampered')
        with patch('agency_projects.run_project', wraps=run_project) as convert:
            result = run_campaign(profile, [self.source], self.root, False, rebuild_receipt=receipt)
        self.assertTrue(result.ok, result.details)
        self.assertEqual(convert.call_count, 1)
        self.assertEqual(output.read_bytes(), b'tampered')

    def test_changed_brand_logo_invalidates_reuse_and_same_receipt_retry(self):
        from agency_projects import run_project
        logo = self.root / 'brand.png'
        Image.new('RGBA', (20, 20), 'red').save(logo)
        profile = {**self.profile, 'delivery_rules': {}, 'watermark': True, 'logo': str(logo)}
        original = run_campaign(profile, [self.source], self.root, False)
        self.assertTrue(original.ok, original.details)
        Image.new('RGBA', (20, 20), 'blue').save(logo)
        with self.assertRaisesRegex(ValueError, 'brand resources changed'):
            run_campaign({}, [], self.root, retry_receipt=original.details['receipt'])
        with patch('agency_projects.run_project', wraps=run_project) as convert:
            rebuilt = run_campaign(profile, [self.source], self.root, False, rebuild_receipt=original.details['receipt'])
        self.assertTrue(rebuilt.ok, rebuilt.details)
        self.assertEqual(convert.call_count, 1)
