"""Jarvis Laptop: lets the Jarvis app on your phone control this Windows laptop over Wi-Fi.

Run start_jarvis_laptop.bat (or: python agent.py). It prints this laptop's address
and a pairing code; type both into Jarvis settings on the phone.
"""
import collections
import datetime
import hmac
import json
import os
import random
import re
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import laptop_tools as tools
import me

CONFIG_FILE = Path(__file__).with_name("config.json")
DEFAULTS = {
    # "ollama" = AI on this laptop (free, offline). "gemini" = Google's AI online.
    "brain": "ollama",
    "ollama_model": "",  # empty = pick the best one you have downloaded
    "ollama_keep_alive": "2m",  # how long it stays in graphics memory after an answer
    "gemini_backup": True,  # use Gemini only when Ollama can't answer
    "gemini_api_key": "",
    "model": "gemini-3.5-flash",
    # Tried in order when the main model is busy (Google's "503 high demand" errors).
    "fallback_models": ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"],
    "port": 8765,
    "code": "",
    # Extra folders that "find files" and "open folder" search (your projects).
    "search_folders": [],
    "name": "",  # what Jarvis calls you; asked in the window at the first start
    # Lets the Jarvis phone app reach this laptop over Wi-Fi with the pairing code. False = this laptop only.
    "phone_link": True,
    # Floating orb on the laptop: click it or press Ctrl+Alt+J to talk. Set to false to turn off.
    "voice": True,
    # Understand simple voice commands offline (downloads a 40 MB speech model once).
    "offline_speech": True,
    # "google" = Indian English, online. "offline" = your voice stays on this laptop.
    "listener": "google",
    "whisper_model": "small.en",  # "base.en" is faster but mishears more
    "save_last_command": True,  # keeps only your latest command in last_command.wav, on this laptop
    # Say "Jarvis" to talk (about 5% of one CPU core). Switch off from the orb's right-click menu.
    "wake_word": True,
    "wake_threshold": 0.8,
    # Spoken briefing once a day, at this time or when the laptop is next on. "" turns it off.
    "briefing_time": "18:05",
    # The big desktop window. False = it opens only when you ask ("Jarvis, open your window").
    "desktop_window": True,
    "desktop_glass": 88,  # how solid the window is, 60 to 100 percent
    "attendance_min": 75,  # your college's minimum attendance, in percent
}

SYSTEM = (
    "You are Jarvis, the assistant of USER, running on their Windows laptop. Commands come from their phone "
    "or are spoken to the laptop, and your reply is read aloud, so answer in one or two short sentences of plain text: "
    "no markdown, no lists, no emoji. Use the tools to act on the laptop; you may call several in a row "
    "(for example find_files then open_file). If a tool returns a question, reply with exactly that question. "
    "Never type passwords, card numbers or OTPs, and never open banking or payment sites to act on them. "
    "Use play_on_youtube only when a song or video is named; to resume, pause or skip what is already playing use media_control. "
    "If the words make no sense, don't use a tool: say you didn't catch that. "
    "If something can't be done with the tools, say so briefly."
)


def system_prompt() -> str:
    return SYSTEM.replace("USER", me.user())


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    if CONFIG_FILE.exists():
        try:
            cfg.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
        except Exception:
            print("config.json is broken, using defaults.")
    if os.environ.get("GEMINI_API_KEY"):
        cfg["gemini_api_key"] = os.environ["GEMINI_API_KEY"]
    me.NAME = str(cfg.get("name") or "")[:40]
    if not cfg.get("code"):
        cfg["code"] = f"{random.SystemRandom().randint(0, 999999):06d}"
        save_config(cfg)
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return socket.gethostbyname(socket.gethostname())


class Jarvis:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.lock = threading.Lock()
        self.pending = None  # (question, action) waiting for "yes"
        self.client = None
        self.chat = None
        self.turns = 0
        self.last_offline = False
        self.assistant = None
        self.voice = None  # set when the orb starts; needed to go offline and wake up
        self.events = collections.deque(maxlen=60)  # what the desktop window shows; never saved to disk
        self._event_id = 0
        self._note_lock = threading.Lock()
        self.busy = 0
        threading.Thread(target=tools.warm_up, daemon=True).start()
        tools.REQUEST_CONFIRMATION = self._request_confirmation
        tools.EXTRA_SEARCH_FOLDERS = cfg.get("search_folders", [])
        self.brain = None
        if cfg.get("brain", "ollama") == "ollama":
            from ollama_brain import OllamaBrain
            self.brain = OllamaBrain(cfg, system_prompt, tools.TOOLS)
            tools.LOOK = self.brain.look
            threading.Thread(target=self._check_ollama, daemon=True).start()
        key = cfg.get("gemini_api_key", "").strip()
        if key:
            try:
                from google import genai
                self.client = genai.Client(api_key=key)
                tools.GEMINI_CLIENT = self.client
                tools.GEMINI_MODEL = cfg["model"]
            except ImportError:
                print("google-genai isn't installed; run: pip install -r requirements.txt")

    def _check_ollama(self):
        try:
            print(f"  Ollama is ready: {self.brain.ensure()}")
        except Exception as e:
            print("Ollama problem:", e)

    def note(self, who, text):
        """Adds a line to the conversation in the desktop window."""
        if text:
            with self._note_lock:
                self._event_id += 1
                self.events.append({"id": self._event_id, "who": who, "text": str(text)[:4000], "time": time.strftime("%H:%M")})

    def _request_confirmation(self, question, action):
        self.pending = (question, action)

    def _new_chat(self, model):
        from google.genai import types
        self.chat = self.client.chats.create(
            model=model,
            config=types.GenerateContentConfig(system_instruction=system_prompt(), tools=tools.TOOLS),
        )
        self.chat_model = model
        self.turns = 0

    def _send(self, content):
        """Sends to Gemini. If Google says the model is busy, waits a moment, then tries the backup models."""
        models = [self.cfg["model"]] + [m for m in self.cfg.get("fallback_models", []) if m]
        last = None
        for i, model in enumerate(models):
            for _attempt in range(2 if i == 0 else 1):
                try:
                    if self.chat is None or self.turns >= 20 or getattr(self, "chat_model", None) != model:
                        self._new_chat(model)
                    self.turns += 1
                    resp = self.chat.send_message(content)
                    if i > 0:
                        print(f"  (used backup model {model} because {models[0]} was busy)")
                    return resp
                except Exception as e:
                    last = e
                    self.chat = None
                    msg = str(e)
                    busy = any(k in msg for k in ("503", "UNAVAILABLE", "overloaded", "high demand", "429", "RESOURCE_EXHAUSTED"))
                    if not busy:
                        raise
                    time.sleep(1.0)
        raise last

    def handle_voice(self, wav: bytes, heard: str, second_guess=None) -> str:
        """A spoken command. [heard] is what the listener on this laptop understood ("" if nothing)."""
        self.last_offline = False
        if heard:
            print(f"[{time.strftime('%H:%M:%S')}] (voice) heard: {heard}")
            return self.handle(heard, second_guess)
        if self.brain is None and self.client is not None:
            reply = self.handle_audio(wav)  # Gemini can listen to the recording itself
            self.note("jarvis", reply)
            return reply
        self.note("jarvis", "I didn't catch that.")
        return "I didn't catch that."

    def _think(self, text: str) -> str:
        """Ollama first. Gemini only if Ollama can't answer and a key is set."""
        now = datetime.datetime.now().strftime("%A %d %B %Y, %I:%M %p")
        problem = NO_MATCH_OFFLINE
        if self.brain is not None:
            try:
                return self.brain.ask(f"[{now}] {text}", has_pending=lambda: self.pending is not None)
            except Exception as e:
                print("Ollama error:", e)
                problem = "Ollama isn't working. " + str(e)[:150]
                if self.pending:
                    return self.pending[0]
        if self.client is None or (self.brain is not None and not self.cfg.get("gemini_backup", True)):
            return problem
        try:
            if self.brain is not None:
                print("  (using Gemini as backup)")
            return (self._send(f"[{now}] {text}").text or "").strip()
        except Exception as e:
            self.chat = None
            print("Gemini error:", e)
            if self.brain is not None:
                return problem
            if "503" in str(e) or "UNAVAILABLE" in str(e):
                return "Gemini is too busy right now. Try again in a minute."
            return "I couldn't reach Gemini from the laptop. " + str(e)[:120]

    def handle_audio(self, wav: bytes) -> str:
        """A spoken command recorded on the laptop. One Gemini request (two only when confirming)."""
        from google.genai import types
        audio = types.Part.from_bytes(data=wav, mime_type="audio/wav")
        if self.pending:
            heard = ""
            for model in [self.cfg["model"]] + list(self.cfg.get("fallback_models", [])):
                try:
                    heard = self.client.models.generate_content(
                        model=model, contents=[audio, "Write exactly the words spoken, nothing else."]).text or ""
                    break
                except Exception as e:
                    print("Gemini error:", e)
            return self._handle(heard)
        with self.lock:
            try:
                now = datetime.datetime.now().strftime("%A %d %B %Y, %I:%M %p")
                resp = self._send([audio, f"[{now}] {me.user()} said this out loud to you. Do what it asks."])
                reply = (resp.text or "").strip()
            except Exception as e:
                self.chat = None
                print("Gemini error:", e)
                if "503" in str(e) or "UNAVAILABLE" in str(e):
                    return "Gemini is too busy right now. Try again in a minute."
                return "I couldn't reach Gemini. " + str(e)[:120]
            if self.pending and not reply.endswith("?"):
                reply = self.pending[0]
            return re.sub(r"[*#`_]+", "", reply) or "Done."

    def handle(self, text: str, second_guess=None, phone=False) -> str:
        if text == "open jarvis window":  # Jarvis.exe was opened again: nothing to talk about
            return self._handle(text)
        self.note("you", text.strip())
        with self._note_lock:
            self.busy += 1
        try:
            reply = self._handle(text, second_guess, phone)
            self.note("jarvis", reply)
            return reply
        finally:
            with self._note_lock:
                self.busy -= 1

    def _presence(self, low: str, phone=False):
        """"Go offline" hides Jarvis until "wake up Jarvis". Never touches the laptop's own power."""
        if self.voice is None:
            return None
        t = re.sub(r"^(please |can you |could you )", "", re.sub(r"[^a-z' ]", "", low)).strip()
        t = re.sub(r"^((hey|ok|okay) )?jarvis ", "", t)
        if WAKE_UP.fullmatch(t):
            was_off = self.voice.standby
            self.voice.wake()
            return "I'm back." if was_off else "I'm awake."
        # On the laptop, "shut down" alone means Jarvis. From the phone it means the laptop, as before.
        if GO_OFFLINE.fullmatch(t) or GO_OFFLINE_NAMED.fullmatch(t) or (not phone and GO_OFFLINE_BARE.fullmatch(t)):
            return self.voice.go_offline()
        return None

    def _handle(self, text: str, second_guess=None, phone=False) -> str:
        text = text.strip()
        if not text:
            return "Yes?"
        with self.lock:
            low = text.lower().strip(" .!?")
            if self.pending:
                question, action = self.pending
                self.pending = None
                if re.fullmatch(r"(yes|yeah|yep|yup|sure|ok|okay|confirm|do it|go ahead)( please)?( do it)?", low):
                    return action()
                if re.fullmatch(r"(no|nope|cancel|stop|don't|do not|never mind|no need|not needed|not now|don't want|don't do)( it)?", low):
                    return "Okay, cancelled."
            presence = self._presence(low, phone)
            if presence is not None:
                return presence
            if self.assistant is not None:
                planned = self.assistant.handle(text)
                if planned is not None:
                    return clean(planned)
            local = offline(text)
            if local is None and second_guess:
                # Not a command as heard: check whether it closely matches one of the usual commands.
                other = second_guess()
                if other:
                    print(f"  (closest command: {other})")
                    local = offline(other)
            if local is not None:
                self.last_offline = True
                return local
            tools.AI_WORDS = (text, phone)
            try:
                reply = self._think(text)
            finally:
                tools.AI_WORDS = None
            if self.pending and not reply.endswith("?"):
                reply = self.pending[0]
            return clean(reply) or "Done."


def clean(reply: str) -> str:
    """Plain text the Windows voice can read."""
    for bad, good in (("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"'), ("\u2014", ", "), ("\u2013", "-"), ("\u00b0", " degrees")):
        reply = reply.replace(bad, good)
    return re.sub(r"[*#`_]+", "", reply).strip()


NO_MATCH_OFFLINE = "I can only do simple commands offline, like open Chrome, volume 40, or search for something."

# "resume song from Spotify", "pause the music", "next song", "play"...
MEDIA = re.compile(r"(play|lay|resume|continue|unpause|pause|stop|drop|next|skip|previous|last)(?: (?:the|this|my))?"
                   r"(?: (?:song|songs|music|track|video|playback))?(?: (?:on|from|in|of) (?:the )?(?:spotify|youtube|chrome))?")

WAKE_UP = re.compile(r"(?:please )?(?:wake up|come back|come online|go online)(?: jarvis)?(?: now)?")
GO_OFFLINE = re.compile(
    r"(?:go (?:off ?line|off)|off ?line|good ?bye|bye(?: bye)?|see you(?: later| tomorrow)?|good ?night|stop listening|"
    r"that's all(?: for now)?|thats all(?: for now)?|you can go|take (?:a )?rest|stand ?by|go (?:to|on) stand ?by|"
    r"(?:turn|switch|power) yourself off|(?:turn|switch) off yourself|shut yourself down)(?: jarvis)?(?: now)?")
# "service" and the others are how the listener often mishears "Jarvis".
GO_OFFLINE_NAMED = re.compile(
    r"(?:shut ?down|turn off|switch off|power off|close|quit|exit|stop|sleep|go to sleep) (?:jarvis|jervis|jarves|service|travis|yourself)(?: now)?")
GO_OFFLINE_BARE = re.compile(r"(?:shut ?down|turn off|switch off|power off|sleep|go to sleep)(?: now)?")

LAPTOP = r"(?: (?:the|my) (?:laptop|pc|computer))?(?: now)?"


def offline(text: str):
    """Simple commands done right here with no internet or API. Returns None when the AI brain is needed."""
    t = re.sub(r"^(hey |ok |okay )?jarvis[,.!]?\s*", "", text.lower().strip(" .!?"))
    t = re.sub(r"^(please |can you |could you )", "", t).strip()
    if not t:
        return None
    if tools.OPEN_WINDOW is not None and re.fullmatch(
            r"(?!open (?:the )?desktop$)(?:open|show|bring up)(?: me)?(?: the| your)?(?: (?:jarvis|desktop|big|main))*(?: (?:window|dashboard|gui|desktop|jarvis))|open up|show yourself", t):
        return tools.OPEN_WINDOW()
    try:
        if m := re.match(r"^(?:search|find|look for)(?: my)? (?:laptop|pc|computer|files?|folders?)(?: for)? (.+)$", t):
            return tools.search_laptop(m.group(1))
        if m := re.match(r"^(?:search|google|look up)(?: google| the web| online)?(?: for)? (.+)$", t):
            return tools.search_web(m.group(1))
        if m := re.match(r"^(?:opens?|launch|start|run) (?:the |my )?(.+?)(?: app)?$", t):
            target = m.group(1)
            if target in tools.KNOWN_FOLDERS or target.endswith(" folder"):
                r = tools.open_folder(target.removesuffix(" folder"))
                return None if r.startswith("I couldn't") else r
            if re.match(r"^[\w-]+\.(com|in|org|net|io|dev|ai|co)\b", target):
                return tools.open_website(target)
            if len(target.split()) > 4 or " and " in target:
                return None
            r = tools.open_app(target)
            return None if r.startswith("I couldn't") else r
        if m := re.match(r"^(?:close|quit|exit|kill) (?:the |my )?(.+?)(?: app)?$", t):
            if len(m.group(1).split()) <= 3:
                return tools.close_app(m.group(1))
        if m := re.search(r"\bvolume (?:to |at )?(\d{1,3})(?: ?%| percent)?$", t):
            return tools.set_volume(int(m.group(1)))
        if re.fullmatch(r"(mute|unmute)( the)?( sound| volume| laptop)?", t):
            return tools.change_volume("mute")
        if re.fullmatch(r"(volume up|louder|turn it up|increase (the )?volume)", t):
            return tools.change_volume("up")
        if re.fullmatch(r"(volume down|quieter|turn it down|decrease (the )?volume|lower (the )?volume)", t):
            return tools.change_volume("down")
        if m := re.search(r"\bbrightness (?:to |at )?(\d{1,3})(?: ?%| percent)?$", t):
            return tools.set_brightness(int(m.group(1)))
        if m := MEDIA.fullmatch(t):
            word = m.group(1)
            return tools.media_control("next" if word in ("next", "skip") else
                                       "previous" if word in ("previous", "last") else word)
        if m := re.match(r"^play (.+?)(?: (?:on|from|in) youtube)?$", t):
            if not re.search(r"\bspotify\b", t):
                return tools.play_on_youtube(m.group(1))
        if m := re.match(r"^type (.+)$", re.sub(r"^(hey |ok )?jarvis[,.!]?\s*", "", text.strip(), flags=re.I), re.I):
            return tools.type_text(m.group(1))
        if re.fullmatch(r"(take a )?screen ?shot" + LAPTOP, t):
            return tools.take_screenshot()
        if re.fullmatch(r"lock" + LAPTOP + r"|lock (the )?screen", t):
            return tools.lock_laptop()
        if re.fullmatch(r"(go to )?sleep" + LAPTOP + r"|put (the |my )?(laptop|pc|computer) to sleep", t):
            return tools.sleep_laptop()
        if re.fullmatch(r"(shut ?down|turn off|power off)" + LAPTOP, t):
            return tools.shutdown_laptop()
        if re.fullmatch(r"(restart|reboot)" + LAPTOP, t):
            return tools.restart_laptop()
        if len(t.split()) <= 6 and re.search(r"\b(battery|cpu|ram|memory usage|system status|laptop status|storage)\b", t):
            return tools.system_status()
        if re.fullmatch(r"(what('s| is) the )?time( is it)?( now)?|what time is it", t):
            return "It's " + datetime.datetime.now().strftime("%I:%M %p").lstrip("0") + "."
        if re.fullmatch(r"(what('s| is) )?(the |today's )?date( today)?|what day is it( today)?", t):
            return "Today is " + datetime.datetime.now().strftime("%A, %d %B %Y") + "."
        if t in ("ping", "hello", "hi", "are you there", "connected", "are you connected", "you there"):
            return "I'm here."
        if t in ("cancel", "never mind", "nevermind", "nothing"):
            return "Okay."
    except Exception as e:
        return f"That didn't work on the laptop: {e}"
    return None


class Handler(BaseHTTPRequestHandler):
    jarvis: Jarvis = None
    code = ""
    strikes: dict = {}

    def log_message(self, fmt, *args):
        pass

    def _send(self, status: int, body: dict):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _authorised(self) -> bool:
        ip = self.client_address[0]
        count, until = self.strikes.get(ip, (0, 0))
        if until > time.time():
            self._send(429, {"reply": "Too many wrong codes. Wait a minute."})
            return False
        given = self.headers.get("X-Jarvis-Code", "")
        if hmac.compare_digest(given.encode(), self.code.encode()):
            self.strikes.pop(ip, None)
            return True
        count += 1
        self.strikes[ip] = (count, time.time() + 60 if count >= 5 else 0)
        self._send(401, {"reply": "The laptop code is wrong. Check the code shown on the laptop."})
        return False

    def do_GET(self):
        if self.path != "/ping":
            return self._send(404, {"reply": "Not found"})
        if self._authorised():
            self._send(200, {"ok": True, "name": socket.gethostname(), "reply": "Your laptop is connected."})

    def do_POST(self):
        if self.path not in ("/command", "/ask"):
            return self._send(404, {"reply": "Not found"})
        if not self._authorised():
            return
        try:
            length = min(int(self.headers.get("Content-Length", 0)), 20000)
            body = json.loads(self.rfile.read(length) or b"{}")
            text = body.get("text", "")
            chat = [{"role": m["role"], "content": str(m["content"])[:4000]} for m in body.get("messages", [])
                    if m["role"] in ("user", "assistant")][-8:]
        except (ValueError, KeyError, TypeError, AttributeError):
            return self._send(400, {"reply": "Bad request."})
        if self.path == "/ask":
            if self.jarvis.brain is None or not chat:
                return self._send(503, {"reply": "Ollama isn't on."})
            try:
                print(f"[{time.strftime('%H:%M:%S')}] phone asks: {chat[-1]['content']}")
                return self._send(200, {"reply": clean(self.jarvis.brain.talk(chat)) or "I don't know."})
            except Exception as e:
                print("Ollama error:", e)
                return self._send(503, {"reply": "Ollama didn't answer."})
        print(f"[{time.strftime('%H:%M:%S')}] phone: {text}")
        reply = self.jarvis.handle(str(text), phone=True)
        print(f"           jarvis: {reply}")
        self._send(200, {"reply": reply})


class Tee:
    """Writes to the black window and to jarvis_log.txt."""

    def __init__(self, window, log):
        self.window, self.log = window, log

    def write(self, text):
        self.log.write(text)
        try:
            return self.window.write(text)
        except UnicodeError:
            return self.window.write(text.encode("ascii", "replace").decode())

    def flush(self):
        self.window.flush()
        self.log.flush()

    def __getattr__(self, name):
        return getattr(self.window, name)


class OneServer(ThreadingHTTPServer):
    """Refuses to start if another Jarvis already has the port (Windows would otherwise allow both)."""
    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def _no_console_setup() -> bool:
    """When started from Jarvis.exe there is no black window: send messages to jarvis_log.txt instead."""
    log = Path(__file__).with_name("jarvis_log.txt")
    try:
        if log.exists() and log.stat().st_size > 1_000_000:
            log.unlink()
    except OSError:
        pass
    f = open(log, "a", encoding="utf-8", buffering=1)
    windowless = sys.stdout is None
    if windowless:
        sys.stdout = sys.stderr = f
    else:
        sys.stdout = Tee(sys.stdout, f)
    print(f"\n--- Jarvis started {time.strftime('%d %b %Y %H:%M:%S')} ---")
    return windowless


def _popup(text: str) -> None:
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "Jarvis", 0x40)
    except Exception:
        print(text)


def _show_running(port: int, code: str) -> bool:
    """Jarvis was opened a second time: ask the one already running to show its window."""
    import urllib.request
    req = urllib.request.Request(f"http://127.0.0.1:{port}/command", data=b'{"text": "open jarvis window"}',
                                 headers={"X-Jarvis-Code": code, "Content-Type": "application/json"})
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=8) as r:
            reply = json.loads(r.read()).get("reply")
        if reply == "Here I am.":  # just double-clicked, so this copy is allowed to give the window the keyboard
            import desktop_ui
            desktop_ui._bring_to_front()
        return reply in ("Opening my window.", "Here I am.")
    except (OSError, ValueError):
        return False


def _desktop(cfg, voice=None, quit_all=None):
    """Gets the desktop window ready. Jarvis works without it if this fails."""
    try:
        import desktop_ui
        ui = desktop_ui.Desktop(Handler.jarvis, cfg, lambda: save_config(cfg),
                                lambda: f"{local_ip()}:{cfg['port']}", voice, quit_all)
        tools.OPEN_WINDOW = ui.open
        if cfg.get("desktop_window", True):
            ui.open()
    except Exception as e:
        print(f"The desktop window is off ({e}).")


def main():
    windowless = _no_console_setup()
    cfg = load_config()
    if cfg["brain"] == "gemini" and not cfg["gemini_api_key"] and sys.stdin and sys.stdin.isatty():
        key = input("Paste your Gemini API key (from aistudio.google.com), or press Enter to skip: ").strip()
        if key:
            cfg["gemini_api_key"] = key
            save_config(cfg)
    port = int(cfg["port"])
    try:
        server = OneServer(("0.0.0.0" if cfg.get("phone_link", True) else "127.0.0.1", port), Handler)
    except OSError:
        if _show_running(port, cfg["code"]):
            return
        _popup("Jarvis is already running. Right-click the orb and choose Quit Jarvis. "
               "If an orb is still there, another copy was hidden underneath: quit that one too.")
        return
    Handler.jarvis = Jarvis(cfg)
    Handler.code = cfg["code"]
    speak = {"say": lambda text: print("Jarvis:", text)}
    try:
        import assistant
        j = Handler.jarvis

        def ask_laptop_only(prompt):
            if j.brain is None:
                raise RuntimeError("Ollama is off")
            return j.brain.talk([{"role": "user", "content": prompt}])
        j.assistant = assistant.Assistant(cfg, lambda text: speak["say"](text), lambda c: offline(c) or "Done.", ask_laptop_only)
        j.assistant.start()
    except Exception as e:
        print(f"Reminders, email and calendar are off ({e}).")
    print("=" * 52)
    print("  JARVIS LAPTOP is running")
    print(f"  Laptop address : {local_ip()}:{port}")
    print(f"  Pairing code   : {cfg['code']}")
    print("  Brain          : " + ("Ollama on this laptop" if Handler.jarvis.brain else "Gemini (" + cfg["model"] + ")" if Handler.jarvis.client else "simple commands (no Gemini key)"))
    print("  Type the address and code into Jarvis settings on your phone.")
    print("  Keep this window open. Press Ctrl+C to stop.")
    if cfg.get("voice", True):
        print('  Talk to Jarvis here: say "Jarvis", click the orb (bottom right) or press Ctrl+Alt+J.')
        print("  Right-click the orb to quit. Drag it to move it.")
    print("=" * 52)
    if windowless and cfg["brain"] == "gemini" and not cfg.get("gemini_api_key"):
        _popup("Jarvis has no Gemini key yet, so it can only do simple commands. "
               "Run start_jarvis_laptop.bat once to paste your key.")
    if cfg.get("voice", True):
        try:
            import voice_ui
            threading.Thread(target=server.serve_forever, daemon=True).start()
            def save_wake(on):
                cfg["wake_word"] = on
                save_config(cfg)
            def save_listener(mode):
                cfg["listener"] = mode
                save_config(cfg)
            voice = voice_ui.Voice(Handler.jarvis, wake_on=cfg.get("wake_word", True), on_wake_change=save_wake,
                                   offline_speech=cfg.get("offline_speech", True),
                                   whisper_model=cfg.get("whisper_model", "small.en"),
                                   save_last=cfg.get("save_last_command", True),
                                   listener=cfg.get("listener", "google"), on_listener_change=save_listener)
            Handler.jarvis.voice = voice
            def announce(text):
                Handler.jarvis.note("jarvis", text)
                voice.announce(text)
            speak["say"] = announce
            voice.start_wake_listener(float(cfg.get("wake_threshold", 0.8)))
            voice_ui.run_orb(voice, on_quit=server.shutdown,
                             on_ready=lambda quit_all: _desktop(cfg, voice, quit_all), open_window=lambda: tools.OPEN_WINDOW and tools.OPEN_WINDOW())
            return
        except ImportError as e:
            print(f"Voice is off ({e}). Phone commands still work.")
        except Exception as e:
            print(f"Voice stopped ({e}). Phone commands still work.")
    if tools.OPEN_WINDOW is None:
        _desktop(cfg, quit_all=server.shutdown)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
