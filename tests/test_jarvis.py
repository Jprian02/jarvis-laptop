"""Run with: python -m unittest discover tests   (nothing here touches the microphone, Ollama or real laptop settings)"""
import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import agent
import assistant
import desktop_ui
import laptop_tools as tools
import me
import student


class FakeVoice:
    state, level, wake_on, wake_ready, wake_phrase, listener = "idle", 0.0, True, True, "Jarvis", "google"
    standby, on_offline = False, None

    def go_offline(self):
        self.standby = True
        return "Going offline."

    def wake(self):
        self.standby = False

    def set_wake(self, on):
        self.wake_on = on


class JarvisTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = Path(tempfile.mkdtemp())
        agent.CONFIG_FILE, student.FILE, assistant.JOBS = tmp / "config.json", tmp / "student.json", tmp / "reminders.json"
        cls.done = []
        tools.open_app = lambda n: cls.done.append(n) or f"Opening {n}."
        tools.set_volume = lambda p: cls.done.append(p) or f"Laptop volume set to {p} percent."
        cls.cfg = agent.load_config()
        cls.cfg["brain"] = "off"
        cls.jarvis = agent.Jarvis(cls.cfg)
        cls.jarvis.assistant = assistant.Assistant(cls.cfg, lambda t: None, lambda c: "", lambda p: "")
        cls.voice = cls.jarvis.voice = FakeVoice()
        cls.ui = desktop_ui.Desktop(cls.jarvis, cls.cfg, lambda: agent.save_config(cls.cfg), lambda: "address", cls.voice)

    def call(self, path, body=None, key=None, host=None):
        head = {"X-Jarvis-Key": self.cfg["desktop_key"] if key is None else key}
        if host:
            head["Host"] = host
        req = urllib.request.Request(f"http://127.0.0.1:{self.ui.port}{path}", data=body and json.dumps(body).encode(), headers=head)
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=20) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, b""

    def test_simple_commands(self):
        self.assertEqual(self.jarvis.handle("Jarvis, open chrome"), "Opening chrome.")
        self.assertEqual(self.jarvis.handle("volume 40"), "Laptop volume set to 40 percent.")

    def test_shutdown_asks_first(self):
        self.assertIn("Should I shut down", self.jarvis.handle("shut down the laptop"))
        self.assertEqual(self.jarvis.handle("no"), "Okay, cancelled.")
        self.assertIsNone(self.jarvis.pending)

    def test_offline_is_only_jarvis(self):
        self.assertEqual(self.jarvis.handle("go offline"), "Going offline.")
        self.assertTrue(self.voice.standby)
        self.assertEqual(self.jarvis.handle("wake up jarvis"), "I'm back.")
        self.assertIn("Should I shut down", self.jarvis.handle("shut down", phone=True))
        self.jarvis.handle("no")

    def test_ai_cannot_guess_power_commands(self):
        tools.AI_WORDS = ("tell me a joke", False)
        try:
            self.assertEqual(tools.lock_laptop(), tools.POWER_REFUSED)
        finally:
            tools.AI_WORDS = None

    def test_college(self):
        self.assertIn("Saved", self.jarvis.handle("DBMS assignment due tomorrow"))
        self.assertIn("dbms", self.jarvis.handle("what's due").lower())

    def test_window_needs_the_key(self):
        self.assertEqual(self.call("/state?after=0")[0], 200)
        self.assertEqual(self.call("/state?after=0", key="wrong")[0], 403)
        self.assertEqual(self.call("/do", {"action": "quit"}, key="")[0], 403)
        self.assertEqual(self.call("/", host="example.com")[0], 403)
        self.assertEqual(self.call("/side")[0], 200)

    def test_name(self):
        self.call("/do", {"action": "name", "value": "  Asha  "})
        self.assertEqual(me.NAME, "Asha")
        self.assertIn("Asha", agent.system_prompt())
        self.assertEqual(json.loads(agent.CONFIG_FILE.read_text(encoding="utf-8"))["name"], "Asha")


if __name__ == "__main__":
    unittest.main()
