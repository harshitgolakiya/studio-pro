from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest
from unittest.mock import patch

from local_ai_text import OllamaError, _chunks, ask_local_ai
from studio_actions import run_action
from studio_runtime import StudioCancelled
from subtitle_tools import load_subtitles


class LocalAITextTests(unittest.TestCase):
    def setUp(self):
        self.cloud_disabled = True
        self.cue_response = None
        self.summary_selection = '{"ids":[4]}'
        self.cancel_generation = None
        self.first_fragment = None
        self.requests = []
        test = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def respond(self, data):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                test.requests.append((self.path, None))
                response = {"cloud": {"disabled": test.cloud_disabled}} if self.path == "/api/status" else {
                    "models": [{"name": "qwen:localtest", "size": 1000}, {"name": "other:cloud", "size": 0}]}
                self.respond(json.dumps(response).encode())

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                test.requests.append((self.path, data))
                if self.path == "/api/show":
                    self.respond(b'{"capabilities":["completion"]}')
                    return
                if test.cancel_generation is not None:
                    test.cancel_generation.set()
                    Event().wait(2)
                    return
                schema = data.get("format", {}).get("properties", {})
                if "ids" in schema:
                    content = test.summary_selection
                else:
                    content = test.cue_response if "cues" in schema else "## Summary\n\nThe meeting began."
                first, rest = content[:8], content[8:]
                if test.first_fragment is not None:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(json.dumps({"response": first}).encode() + b"\n")
                    self.wfile.flush()
                    if test.first_fragment.wait(3):
                        self.wfile.write(json.dumps({"response": rest, "done": True}).encode() + b"\n")
                    return
                stream = [{"response": first}, {"response": rest, "done": True, "done_reason": "stop"}]
                self.respond(b"".join(json.dumps(item).encode() + b"\n" for item in stream))

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.enterContext(patch("local_ai_text._PORT", server.server_port))
        self.enterContext(patch("settings.load_settings", return_value={}))
        directory = self.enterContext(TemporaryDirectory())
        self.root = Path(directory)

    def test_summarizes_through_loopback_using_explicit_local_model(self):
        source = self.root / "meeting.txt"
        source.write_text("Hello. Good afternoon. This is the meeting. Let's begin. The budget was not approved. Thank you.", encoding="utf-8")
        result = run_action("ai-summarize-text", [source], self.root)
        self.assertEqual(result.outputs[0].name, "meeting-summary.md")
        self.assertEqual(result.outputs[0].read_text(encoding="utf-8"), "# Summary\n\n- The budget was not approved.\n")
        self.assertEqual([route for route, _ in self.requests], ["/api/status", "/api/tags", "/api/show", "/api/generate"])
        self.assertEqual(self.requests[-1][1]["model"], "qwen:localtest:local")

    def test_cloud_enabled_server_receives_no_document_text(self):
        self.cloud_disabled = False
        source = self.root / "notes.txt"
        source.write_text("Private notes", encoding="utf-8")
        with self.assertRaisesRegex(OllamaError, "Turn off Cloud"):
            run_action("ai-summarize-text", [source], self.root)
        self.assertEqual(self.requests, [("/api/status", None)])
        self.assertEqual(list(self.root.iterdir()), [source])

    def test_caption_cleanup_retains_timestamps_speakers_and_count(self):
        self.cue_response = json.dumps({"cues": [{"id": 0, "text": "Hello."}, {"id": 1, "text": "See you at 7:30."}]})
        source = self.root / "clips.vtt"
        source.write_text("WEBVTT\n\n00:00:01.022 --> 00:00:03.000\n<v Jo>hello\n\n00:00:04.005 --> 00:00:06.100\n<v Mia>see you at 6:30\n", encoding="utf-8")
        result = run_action("ai-clean-text", [source], self.root)
        before, after = load_subtitles(source), load_subtitles(result.outputs[0])
        self.assertEqual([(cue.start, cue.end, cue.speaker) for cue in before], [(cue.start, cue.end, cue.speaker) for cue in after])
        self.assertEqual([cue.text for cue in after], ["Hello.", "see you at 6:30"])
        self.cue_response = '{"cues":[{"id":1,"text":"Missing first cue"}]}'
        with self.assertRaisesRegex(OllamaError, "changed the subtitle cue list"):
            run_action("ai-clean-text", [source], self.root)
        self.assertEqual(len(list(self.root.glob("*-cleaned*.vtt"))), 1)

    def test_answer_fragments_are_delivered_before_completion(self):
        self.first_fragment = Event()
        fragments = []

        def receive(fragment):
            fragments.append(fragment)
            self.first_fragment.set()

        answer, model = ask_local_ai("Summarize the meeting.", on_text=receive)
        self.assertEqual(model, "qwen:localtest")
        self.assertEqual(len(fragments), 2)
        self.assertEqual(answer, "".join(fragments))

    def test_long_multilingual_text_stays_whole_across_chunk_boundaries(self):
        text = "hello 🌍\n世界 مرحبا café" * 80
        chunks = list(_chunks(text, 17))
        self.assertTrue(all(len(chunk.encode("utf-8")) <= 17 for chunk in chunks))
        no_whitespace = lambda value: "".join(value.split())
        self.assertEqual(no_whitespace("".join(chunks)), no_whitespace(text))

    def test_cleanup_rejects_new_words_when_the_meaning_changes(self):
        from local_ai_text import _preserve_wording

        original = "we approved the budget today"
        self.assertEqual(_preserve_wording(original, "We approved the budget today."), "We approved the budget today.")
        self.assertEqual(_preserve_wording(original, "The request was denied."), original)
        self.assertEqual(_preserve_wording(original, "We did not approve the budget today."), original)
        self.assertEqual(_preserve_wording("dont send it", "Don't send it."), "Don't send it.")

    def test_summary_never_uses_text_generated_by_the_model(self):
        from local_ai_text import _select_summary_passages

        passages = ["The budget was not approved.", "Mina will send a new quote.", "The meeting ended."]
        with patch("local_ai_text._generate", return_value='{"ids":[8],"text":"The budget was approved."}'):
            selected = _select_summary_passages(passages, "starter", None, 2)
        self.assertEqual(selected, passages[:2])

    def test_summary_retains_clear_decisions_and_commitments_when_model_picks_filler(self):
        from local_ai_text import _select_summary_passages

        passages = ["Mina: Can everyone hear me?", "Mina: We did not approve the budget.",
                    "Omar: Mina will send the revised quote on Friday.", "Omar: Thanks everyone."]
        with patch("local_ai_text._generate", return_value='{"ids":[0]}'):
            selected = _select_summary_passages(passages, "starter", None, 2)
        self.assertEqual(selected, passages[1:3])

    def test_subtitle_summary_preserves_speakers_timestamps_and_negation(self):
        source = self.root / "meeting.vtt"
        source.write_text("WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n<v Mina>We did not approve $2400.\n\n"
                          "00:00:05.000 --> 00:00:08.000\n<v Omar>Mina will send the revised quote on Friday.\n", encoding="utf-8")
        result = run_action("ai-summarize-text", [source], self.root)
        self.assertEqual(result.outputs[0].read_text(encoding="utf-8"), "# Summary\n\n"
                         "- 00:00:01.000 Mina: We did not approve $2400.\n"
                         "- 00:00:05.000 Omar: Mina will send the revised quote on Friday.\n")

    def test_cancel_interrupts_generation_before_first_token(self):
        self.cancel_generation = Event()
        source = self.root / "voice.txt"
        source.write_text("Some text to clean up.", encoding="utf-8")
        with self.assertRaises(StudioCancelled):
            run_action("ai-clean-text", [source], self.root, cancel_check=self.cancel_generation.is_set)
        self.assertEqual(list(self.root.iterdir()), [source])
