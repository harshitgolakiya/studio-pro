from pathlib import Path
import tempfile
import tarfile
import shutil
import unittest
from unittest.mock import patch
import wave
from natural_speech import preview_script, speech_chunks, speech_plan, write_speech_pause, install_voice_descriptors, voice_ready
from speech_pronunciation import apply_pronunciations, parse_pronunciations
from studio_runtime import StudioCancelled


class NaturalSpeechTests(unittest.TestCase):
    def test_pronunciations_match_exact_whole_terms_and_apply_only_once(self):
        rules = parse_pronunciations("US => you ess\nNew York => new yawk\nNew => fresh\nfresh => crisp")
        source = "Tell us in New York, US. A New sign for USDC."
        self.assertEqual(apply_pronunciations(source, rules),
                         "Tell us in new yawk, you ess. A fresh sign for USDC.")
        with self.assertRaisesRegex(ValueError, "Line 2 repeats"):
            parse_pronunciations("US => you ess\nUS => united states")

    def test_paragraphs_and_sentence_boundaries_are_preserved(self):
        text = 'That is wonderful! Really?\n\nTake your time. ' + ('A long sentence. ' * 120)
        chunks = speech_chunks(text)
        self.assertEqual(chunks[0], 'That is wonderful! Really?')
        self.assertTrue(all(len(chunk) <= 800 for chunk in chunks))
        self.assertEqual(' '.join(' '.join(chunks).split()), ' '.join(text.split()))

    def test_paragraph_pause_is_longer_than_a_synthesis_chunk_boundary(self):
        script = "An unusually long sentence is split here.\n\nA fresh paragraph."
        plan = speech_plan(script, limit=24)
        self.assertEqual([pause for _, pause in plan], [0.0, 0.03, 0.26])
        self.assertEqual(speech_plan(script, limit=24, paragraph_pause=1.25),
                         [*plan[:-1], (plan[-1][0], 1.25)])

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'pacing.wav'
            with wave.open(str(path), 'wb') as output:
                output.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))
                output.writeframes(b'\x01\x00')
                write_speech_pause(output, plan[-1][1], 1.25)
                output.writeframes(b'\x01\x00')
            with wave.open(str(path), 'rb') as output:
                self.assertEqual(output.readframes(output.getnframes()), b'\x01\x00' + bytes(9984) + b'\x01\x00')

    def test_preview_prefers_a_complete_sentence(self):
        first = "The first draft is ready to share with the team."
        self.assertEqual(preview_script(first + " Please read " + "the report " * 60, limit=63), first)
        self.assertEqual(preview_script("Please read the document carefully", limit=25), "Please read the document")

    def test_narration_prefers_dialogue_and_clause_boundaries(self):
        opening = "“Are we ready to go?”"
        clause = "Dr. Maya Rao opened the report,"
        text = f"{opening} {clause} then she looked around the room."
        plan = speech_plan(text, limit=32)
        self.assertEqual(plan[0], (opening, 0.0))
        self.assertEqual(plan[1], (clause, 0.09))
        self.assertEqual(plan[2][1], 0.06)
        self.assertEqual(" ".join(chunk for chunk, _ in plan), text)

    def test_preview_does_not_stop_at_a_title_or_initial(self):
        opening = "Around half an hour after breakfast, Dr. Maya A. Rao opened the report."
        text = opening + " “Are we ready?” She waited for a response."
        self.assertEqual(preview_script(text, limit=76), opening)

    def test_document_voiceover_uses_readable_text_and_preserves_paragraphs(self):
        from doc_converter import to_plain_text

        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'script.md'
            source.write_text('## Outline\n\n**Meet at noon.**\n\n[Read the brief](https://example.invalid/brief)\n',
                              encoding='utf-8')
            self.assertEqual(speech_chunks(to_plain_text(source)), ['Outline', 'Meet at noon.', 'Read the brief'])
            literal = source.with_suffix('.txt')
            literal.write_text('* marks an optional step', encoding='utf-8')
            self.assertEqual(to_plain_text(literal).strip(), '* marks an optional step')

    def test_installer_and_corrupt_descriptor_detection(self):
        import model_catalog
        with tempfile.TemporaryDirectory() as td:
            root = Path(td);source=root/'source'/'kokoro';source.mkdir(parents=True)
            for name in ('model.onnx','voices.bin','tokens.txt','lexicon-us-en.txt','lexicon-gb-en.txt'):(source/name).write_bytes(b'fixture')
            (source/'espeak-ng-data').mkdir();(source/'espeak-ng-data'/'data').write_bytes(b'data')
            archive=root/'model.tar.bz2'
            with tarfile.open(archive,'w:bz2') as tar:tar.add(source,arcname='kokoro')
            entry=next(e for e in model_catalog.catalog() if e.key=='voice-kokoro-v1')
            with patch('model_catalog.model_directory',return_value=root/'models'), patch('model_catalog._download',side_effect=lambda url,path,**kw:shutil.copy2(archive,path)):
                target=model_catalog.install(entry)
                self.assertTrue(model_catalog.is_installed(entry))
                self.assertEqual(len(list((target/'voices').glob('*.voice.json'))),4)
                marker=target/'voices'/'af_heart.voice.json'
                self.assertTrue(voice_ready(marker))
                (target/'model.onnx').write_bytes(b'')
                self.assertFalse(voice_ready(marker))
                (target/'model.onnx').write_bytes(b'fixture')
                marker.write_text('{broken')
                self.assertFalse(voice_ready(marker))

    def test_cancelled_synthesis_does_not_publish_output(self):
        from speech_engine import synthesize_speech
        with tempfile.TemporaryDirectory() as td:
            output=Path(td)/'speech.wav'
            with self.assertRaises(StudioCancelled):synthesize_speech('Hello.',output,cancel_check=lambda:True)
            self.assertFalse(output.exists())
