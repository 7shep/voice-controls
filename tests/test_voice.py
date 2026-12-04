import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import voice  # noqa: E402


class WakeTest(unittest.TestCase):
    def test_request_after_wake(self):
        self.assertEqual(voice.parse_wake("Hey Claude, what's on my calendar?"), "what's on my calendar?")

    def test_common_mishearings(self):
        for heard in ("Hey Cloud, check the build.", "Okay Claude check the build", "hey, clawed. check the build"):
            self.assertEqual(voice.parse_wake(heard).rstrip("."), "check the build")

    def test_bare_wake(self):
        self.assertEqual(voice.parse_wake("Hey Claude."), "")

    def test_short_lead_in_allowed(self):
        self.assertEqual(voice.parse_wake("Uh, hey Claude, note buy milk"), "note buy milk")

    def test_not_addressed(self):
        self.assertIsNone(voice.parse_wake("push B, they're all rotating"))
        self.assertIsNone(voice.parse_wake("I was telling my friend yesterday about hey Claude and stuff"))
        self.assertIsNone(voice.parse_wake("Claude is pretty good at this"))


class RouteTest(unittest.TestCase):
    def test_captures(self):
        self.assertEqual(voice.route("note: buy milk"), ("capture", "note", "buy milk"))
        self.assertEqual(voice.route("take a note that the lab is due Friday"),
                         ("capture", "note", "the lab is due Friday"))
        self.assertEqual(voice.route("Idea, a voice-controlled planner."), ("capture", "idea", "a voice-controlled planner."))
        self.assertEqual(voice.route("to-do email the TA"), ("capture", "todo", "email the TA"))
        self.assertEqual(voice.route("remind me to stretch"), ("capture", "todo", "stretch"))

    def test_words_that_only_look_like_captures(self):
        self.assertEqual(voice.route("notes app sync is broken, look into it")[0], "claude")
        self.assertEqual(voice.route("note")[0], "claude")

    def test_follow_up(self):
        self.assertEqual(voice.route("also check the tests"), ("claude", "check the tests", True))
        self.assertEqual(voice.route("summarize today's inbox"), ("claude", "summarize today's inbox", False))


class AgentTest(unittest.TestCase):
    def test_name_from_first_words(self):
        self.assertEqual(voice.agent_name("check the build and fix any failing tests please."),
                         "voice: check the build and fix any")
        self.assertEqual(voice.spoken("voice: check the build"), "check the build")
        self.assertEqual(voice.spoken("Morning brief"), "Morning brief")

    def test_failure_never_reads_the_command_line(self):
        argv = ["C:/claude.exe", "-p", "--append-system-prompt", voice.VOICE_NOTE]
        self.assertEqual(voice.failure(voice.subprocess.TimeoutExpired(argv, 1800)), "timed out after 30 minutes")
        self.assertEqual(voice.failure(voice.subprocess.TimeoutExpired(argv, 60)), "timed out after 1 minute")
        self.assertEqual(voice.failure(voice.subprocess.TimeoutExpired(argv, 45)), "timed out after 45 seconds")
        self.assertEqual(voice.failure(RuntimeError("no output")), "failed: no output")
        self.assertEqual(voice.failure(FileNotFoundError(2, "missing", argv[0])),
                         "failed with FileNotFoundError, details in voice.log")

    def test_timed_out_agent_says_so(self):
        said = []

        class Speaker:
            def say(self, text):
                said.append(text)

        agents = voice.Agents({"agent_timeout_s": 1800}, Speaker())
        argv = ["C:/claude.exe", "--append-system-prompt", voice.VOICE_NOTE]

        def ask(prompt, resume):
            raise voice.subprocess.TimeoutExpired(argv, 1800)

        agents.ask = ask
        chime, voice.chime = voice.chime, lambda *tones: None
        try:
            with self.assertLogs(voice.log, "WARNING") as logs:
                agents._run("check the build", False, None)
        finally:
            voice.chime = chime
        self.assertEqual(said, ["check the build timed out after 30 minutes"])
        self.assertNotIn(voice.VOICE_NOTE, "\n".join(logs.output))

    def test_silent_brain_mode_puts_the_result_on_the_page(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        path = os.path.join(d, "voice.json")
        agents = voice.Agents({"speak": False, "default_route": "brain", "brain_queue": path}, voice.Speaker(False, 400))
        agents.ask = lambda prompt, resume: ("s1", "Tests pass.")
        agents._run("run the tests", False, None)
        with open(path, encoding="utf-8") as f:
            self.assertEqual([(e["cmd"], e["q"]) for e in json.load(f)], [("done", "Tests pass.")])


class InboxTest(unittest.TestCase):
    def test_appends_inbox_lines(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "inbox.md")
            voice.append_inbox(path, "note", "first  thing")
            voice.append_inbox(path, "todo", "second")
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        self.assertEqual(lines[0], "# Inbox")
        self.assertRegex(lines[1], r"^- \d{4}-\d\d-\d\d \d\d:\d\d · note · first thing$")
        self.assertRegex(lines[2], r"· todo · second$")


class ConfigTest(unittest.TestCase):
    def test_defaults_need_nothing_else_installed(self):
        cfg = voice.load_config(None)
        self.assertEqual(cfg["inbox"], os.path.join(voice.HERE, "inbox.md"))
        self.assertEqual(cfg["claude_cwd"], os.path.expanduser("~"))

    def test_config_file_overrides(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write('{"inbox": "~/notes/inbox.md", "claude_cwd": "%s"}' % d.replace("\\", "/"))
            cfg = voice.load_config(path)
        self.assertEqual(cfg["inbox"], os.path.expanduser("~/notes/inbox.md"))
        self.assertEqual(os.path.normpath(cfg["claude_cwd"]), os.path.normpath(d))


class HandlerTest(unittest.TestCase):
    def test_bare_wake_then_request(self):
        h = voice.Handler(voice.load_config(None), dry_run=True)
        self.assertEqual(h.text("Hey Claude."), ("wake",))
        self.assertEqual(h.text("note pick up laundry"), ("capture", "note", "pick up laundry"))
        self.assertIsNone(h.text("nice shot"))  # the window closed after the request


class MicTest(unittest.TestCase):
    def frames_from(self, streams, n):
        """The first n frames mic_frames yields when each opened stream delivers the next list of frames, then stops."""
        opened = []

        class Stream:
            def __init__(self, callback):
                self.callback = callback

            def __enter__(self):
                for f in streams[len(opened)]:
                    self.callback(f, voice.FRAME, None, None)
                opened.append(self)

            def __exit__(self, *exc):
                return False

        old = voice.STALL_S
        voice.STALL_S = 0.1  # 3 frames, and a 0.1 s wait for audio
        try:
            gen = voice.mic_frames(None, open_stream=Stream)
            return [next(gen) for _ in range(n)], len(opened)
        finally:
            voice.STALL_S = old

    def test_reopens_a_stream_that_stops_sending(self):
        a, b = b"\x01" * voice.FRAME * 2, b"\x02" * voice.FRAME * 2
        got, opened = self.frames_from([[a], [b]], 2)
        self.assertEqual((got, opened), ([a, b], 2))

    def test_reopens_a_stream_of_digital_silence(self):
        zero, b = bytes(voice.FRAME * 2), b"\x02" * voice.FRAME * 2
        got, opened = self.frames_from([[zero] * 10, [b]], 4)
        self.assertEqual((got[-1], opened), (b, 2))
        self.assertEqual(got[:3], [zero] * 3)


class WakeGateTest(unittest.TestCase):
    """The wake-model gate, with one-byte frames: b"." is silence, anything else speech, b"W" where the model fires."""

    CFG = {"silence_ms": 3 * voice.FRAME_MS, "max_utterance_s": 30}

    def gate(self, frames, expecting=lambda: False):
        seen = []

        def fired(f):
            seen.append(f)
            return f == b"W"
        out = list(voice.wake_utterances(frames, self.CFG, fired, expecting, is_speech=lambda f: f != b"."))
        self.assertEqual(seen, frames)  # the model hears every frame, recording or not
        return out

    def test_speech_without_the_wake_word_is_never_transcribed(self):
        self.assertEqual(self.gate([b"s"] * 200 + [b"."] * 10), [])

    def test_wake_records_from_the_preroll_to_silence(self):
        self.assertEqual(self.gate([b"a", b"b", b"W", b"c", b".", b"d", b".", b".", b".", b"e"]), [b"abWc.d..."])

    def test_preroll_is_capped(self):
        n = voice.PREROLL_MS // voice.FRAME_MS
        out = self.gate([b"x"] * 10 + [b"p"] * (n - 1) + [b"W", b".", b".", b"."])
        self.assertEqual(out, [b"p" * (n - 1) + b"W..."])

    def test_bare_wake_lets_the_next_utterance_through(self):
        out = self.gate([b"."] * 5 + [b"s"] * 6 + [b"."] * 3, expecting=lambda: True)
        self.assertEqual(out, [b"." * 5 + b"s" * 6 + b"..."])  # pre-roll from before speech started, then the request

    def test_fires_once_per_rising_edge(self):
        scores = iter([0.1, 0.6, 0.7, 0.2, 0.9, 0.5])
        fired = voice.rising(lambda f: next(scores), 0.5)
        self.assertEqual([fired(b"") for _ in range(6)], [False, True, False, False, True, False])

    def test_false_trigger_is_dropped_and_bare_wake_still_works(self):
        cfg = dict(voice.load_config(None), wake_model="hey_claude.onnx")
        h = voice.Handler(cfg, dry_run=True)
        heard = iter(["nice shot, cloud's pretty", "uh push B they're rotating, hey Claude.", "note buy milk", "gg"])
        transcribe, voice.transcribe = voice.transcribe, lambda model, pcm: next(heard)
        got = []
        text, h.text = h.text, lambda t: got.append(text(t)) or got[-1]
        try:
            voice.listen_wake(None, h, [b""] * 4)
        finally:
            voice.transcribe = transcribe
        self.assertEqual(got, [None, ("wake",), ("capture", "note", "buy milk"), None])

    def test_wake_model_path_is_relative_to_the_script_and_a_missing_one_falls_back(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write('{"wake_model": "voice.py"}')  # any file that exists next to voice.py
            self.assertEqual(voice.load_config(path)["wake_model"], os.path.join(voice.HERE, "voice.py"))
            with open(path, "w", encoding="utf-8") as f:
                f.write('{"wake_model": "no_such_model.onnx"}')
            self.assertIsNone(voice.load_config(path)["wake_model"])
        self.assertIsNone(voice.load_config(None)["wake_model"])



class PageRouteTest(unittest.TestCase):
    def test_page_commands(self):
        for said in ("pin that", "Pin those.", "pin it", "pin them!"):
            self.assertEqual(voice.route(said), ("page", "pin"), said)
        for said in ("back", "go back", "Back to today.", "today", "show me today", "show today"):
            self.assertEqual(voice.route(said), ("page", "today"), said)
        for said in ("all panels", "show me everything", "show everything", "show all panels"):
            self.assertEqual(voice.route(said), ("page", "all"), said)

    def test_view_requests(self):
        self.assertEqual(voice.route("show me exam week"), ("view", "exam week"))
        self.assertEqual(voice.route("pull up, the calc notes"), ("view", "the calc notes"))
        self.assertEqual(voice.route("put up my lab schedule."), ("view", "my lab schedule."))

    def test_other_phrasings_are_not_hijacked(self):
        self.assertEqual(voice.route("open the readme"), ("claude", "open the readme", False))
        self.assertEqual(voice.route("show the diff to Matt"), ("claude", "show the diff to Matt", False))
        self.assertEqual(voice.route("show me"), ("claude", "show me", False))

    def test_brain_default_route(self):
        self.assertEqual(voice.route("what's overdue?", "brain"), ("view", "what's overdue?"))
        self.assertEqual(voice.route("open up my ideas", "brain"), ("view", "open up my ideas"))
        self.assertEqual(voice.route("and what about Friday?", "brain"), ("view", "and what about Friday?"))
        self.assertEqual(voice.route("agent, run the tests", "brain"), ("claude", "run the tests", False))
        self.assertEqual(voice.route("note buy milk", "brain"), ("capture", "note", "buy milk"))
        self.assertEqual(voice.route("what's overdue?"), ("claude", "what's overdue?", False))  # default unchanged

    def test_cancel(self):
        for said in ("stop", "Stop.", "cancel", "never mind", "nevermind!"):
            self.assertEqual(voice.route(said), ("cancel",), said)
        self.assertEqual(voice.route("stop the build"), ("claude", "stop the build", False))


class QueuePageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "sub", "voice.json")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def read(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def test_writes_entries_and_leaves_no_tmp_file(self):
        voice.queue_page(self.path, "pin")
        voice.queue_page(self.path, "view", "  exam   week ")
        entries = self.read()
        self.assertEqual([e["cmd"] for e in entries], ["pin", "view"])
        self.assertEqual(entries[1]["q"], "exam week")
        self.assertEqual(len(entries[0]["id"]), 32)
        self.assertIsInstance(entries[0]["at"], float)
        self.assertFalse(os.path.exists(self.path + ".tmp"))

    def test_keeps_last_ten(self):
        for i in range(12):
            voice.queue_page(self.path, "view", "q%d" % i)
        self.assertEqual([e["q"] for e in self.read()], ["q%d" % i for i in range(2, 12)])

    def test_trims_question_to_300(self):
        voice.queue_page(self.path, "view", "x" * 1000)
        self.assertEqual(len(self.read()[0]["q"]), 300)

    def test_survives_invalid_existing_file(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w", encoding="utf-8") as f:
            f.write("{not json")
        voice.queue_page(self.path, "all")
        self.assertEqual([e["cmd"] for e in self.read()], ["all"])

    def test_handler_queues_and_dry_run_does_not(self):
        cfg = voice.load_config(None)
        cfg["brain_queue"] = self.path
        cfg["speak"] = False
        h = voice.Handler(cfg)
        h.text("Hey Claude, show me exam week")
        h.text("Hey Claude, pin that")
        self.assertEqual([(e["cmd"], e["q"]) for e in self.read()], [("view", "exam week"), ("pin", "")])
        dry = voice.Handler(cfg, dry_run=True)
        dry.text("Hey Claude, all panels")
        self.assertEqual(len(self.read()), 2)


if __name__ == "__main__":
    unittest.main()
