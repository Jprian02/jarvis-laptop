"""Jarvis on the laptop itself: a small floating dotted orb. Say "Jarvis", click it, or press Ctrl+Alt+J.

Light on purpose: the "Jarvis" listener runs offline and uses about 5% of one CPU core
(switch it off from the orb's right-click menu while gaming), and replies use the free
built-in Windows voice.
"""
import os
import io
import json
import math
import re
import subprocess
import threading
import time
import wave

RATE = 16000
BLOCK = 1600  # 0.1 s
WAKE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wake_models")
VOSK_NAME = "vosk-model-small-en-us-0.15"
VOSK_URL = "https://alphacephei.com/vosk/models/" + VOSK_NAME + ".zip"


# Only harmless, easily undone commands belong here.
COMMANDS = ["resume song", "resume music", "resume the song", "play music", "play the music", "play song", "pause",
            "pause song", "pause the song", "pause music", "pause the music", "stop the music", "next song", "skip song",
            "previous song", "volume up", "volume down", "mute", "open chrome", "open youtube", "open settings",
            "open calculator", "open notepad", "open downloads", "take a screenshot", "what time is it", "battery"]


class LocalEars:
    """Offline speech-to-text. Whisper (accurate, 150 MB) once it has loaded, Vosk (small, 40 MB) until then.
    Only runs for a moment after you speak."""

    def __init__(self, enabled=True, whisper_model="small.en"):
        self.whisper_name = whisper_model
        self.model = None
        self.whisper = None
        self.loading = enabled
        if enabled:
            threading.Thread(target=self._load_whisper, daemon=True).start()
            threading.Thread(target=self._load, daemon=True).start()

    @property
    def ready(self):
        return self.model is not None or self.whisper is not None

    def _load_whisper(self):
        try:
            from faster_whisper import WhisperModel
            folder = os.path.join(WAKE_DIR, "whisper")
            def load(name, offline):
                return WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=4,
                                    download_root=folder, local_files_only=offline)
            try:
                self.whisper = load(self.whisper_name, True)
            except Exception:
                try:  # use the smaller one, if it's here, while the better one downloads
                    self.whisper = load("base.en", True)
                except Exception:
                    pass
                print(f"  Downloading a more accurate listener, Whisper {self.whisper_name} (about 480 MB, one time)...")
                self.whisper = load(self.whisper_name, False)
            print(f"  Whisper listener is ready ({self.whisper_name}).")
        except Exception as e:
            print(f"Whisper is off ({e}). Using the smaller listener.")

    def _load(self):
        try:
            from vosk import Model, SetLogLevel
            SetLogLevel(-1)
            path = os.path.join(WAKE_DIR, VOSK_NAME)
            if not os.path.isdir(path):
                import urllib.request
                import zipfile
                print("  Downloading the offline speech model (40 MB, one time)...")
                os.makedirs(WAKE_DIR, exist_ok=True)
                tmp = os.path.join(WAKE_DIR, "vosk-download.zip")
                urllib.request.urlretrieve(VOSK_URL, tmp)
                with zipfile.ZipFile(tmp) as z:
                    z.extractall(WAKE_DIR)
                os.remove(tmp)
            self.model = Model(path)
            print("  Offline speech is ready: simple commands work without internet.")
        except Exception as e:
            print(f"Offline speech is off ({e}). Whisper is used instead if it loads.")
        finally:
            self.loading = False

    def closest_command(self, pcm: bytes) -> str:
        """Listens again for the usual commands only. Returns one if it's a clear match, else ""."""
        if self.model is None:
            return ""
        try:
            from vosk import KaldiRecognizer
            rec = KaldiRecognizer(self.model, RATE, json.dumps(COMMANDS + ["[unk]"]))
            rec.SetWords(True)
            rec.AcceptWaveform(pcm)
            found = json.loads(rec.FinalResult())
            words = found.get("result", [])
            text = found.get("text", "").strip()
            if text in COMMANDS and words and min(w["conf"] for w in words) >= 0.9:
                return text
        except Exception as e:
            print("Offline speech error:", e)
        return ""

    def hear(self, pcm: bytes) -> str:
        if self.whisper is not None:
            try:
                import numpy as np
                audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
                peak = float(np.abs(audio).max()) if audio.size else 0.0
                if peak > 0:
                    audio = audio * min(0.9 / peak, 20.0)  # bring quiet microphones up
                parts, _ = self.whisper.transcribe(
                    audio, language="en", beam_size=3, condition_on_previous_text=False, without_timestamps=True,
                    initial_prompt="Open Spotify. Resume song. Pause the music. Next song. Open Chrome, WhatsApp, VS Code. Volume 40.")
                parts = list(parts)
                sure = min((p.avg_logprob for p in parts), default=0.0)
                print(f"  (listener) confidence {sure:.2f}")
                return " ".join(p.text.strip() for p in parts if p.no_speech_prob < 0.8).strip()
            except Exception as e:
                print("Whisper error:", e)
        if self.model is None:
            return ""
        try:
            from vosk import KaldiRecognizer
            rec = KaldiRecognizer(self.model, RATE)
            rec.AcceptWaveform(pcm)
            return json.loads(rec.FinalResult()).get("text", "").strip()
        except Exception as e:
            print("Offline speech error:", e)
            return ""


SPEAKER_PS = (
    "Add-Type -AssemblyName System.Speech;"
    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
    "try { $s.SelectVoiceByHints([System.Speech.Synthesis.VoiceGender]::Male) } catch {};"
    "$s.Rate = 1;"
    "[Console]::Out.WriteLine('READY'); [Console]::Out.Flush();"
    "while (($l = [Console]::In.ReadLine()) -ne $null) {"
    " if ($l.Length -gt 0) { $s.Speak($l) }; [Console]::Out.WriteLine('DONE'); [Console]::Out.Flush() }"
)


class Speaker:
    """Keeps the Windows voice warmed up so replies start straight away."""

    def __init__(self):
        self.proc = None
        self.lock = threading.Lock()
        threading.Thread(target=self._ensure, daemon=True).start()

    def _ensure(self):
        with self.lock:
            if self.proc and self.proc.poll() is None:
                return True
            try:
                self.proc = subprocess.Popen(
                    ["powershell", "-NoProfile", "-Command", SPEAKER_PS],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="ascii",
                    errors="replace", bufsize=1, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                self.proc.stdout.readline()  # READY
                return True
            except Exception as e:
                print("Couldn't start the voice:", e)
                self.proc = None
                return False

    def say(self, text):
        if not self._ensure():
            return
        p = self.proc
        try:
            p.stdin.write(" ".join(text.split()) + "\n")
            p.stdin.flush()
            while True:
                line = p.stdout.readline()
                if not line or line.strip() == "DONE":
                    break
        except Exception:
            pass

    def stop(self):
        p = self.proc
        self.proc = None
        if p and p.poll() is None:
            p.kill()
        threading.Thread(target=self._ensure, daemon=True).start()  # warm up again


ACTION_STARTS = ("Opening", "Closing", "Searching", "Here's", "Laptop volume", "Laptop brightness", "Typed",
                 "Done", "Turning", "Screenshot saved", "Laptop locked", "Putting", "Okay.")


class Voice:
    """Records one spoken command, sends it to Jarvis, speaks the reply."""

    def __init__(self, jarvis, wake_on=True, on_wake_change=None, offline_speech=True,
                 whisper_model="small.en", save_last=True, listener="google", on_listener_change=None):
        self.jarvis = jarvis
        self.ears = LocalEars(offline_speech, whisper_model)
        self.save_last = save_last
        self.listener = listener
        self._on_listener_change = on_listener_change
        self.speaker = Speaker()
        self.wake_on = wake_on
        self.wake_ready = False
        self.wake_phrase = "Jarvis"
        self._on_wake_change = on_wake_change
        self._quiet_until = 0.0
        self.standby = False  # offline: orb hidden, only "wake up Jarvis" is listened for
        self.on_offline = None  # closes the desktop window
        self.state = "idle"  # idle | listening | thinking | speaking
        self.level = 0.0
        self.last_reply = ""
        self._busy = threading.Lock()
        self._stop_listening = False

    # ---------------------------------------------------------- offline and awake
    def go_offline(self):
        """Hides Jarvis. Returns what to say."""
        self.standby = True
        if self.on_offline:
            threading.Timer(1.5, lambda: self.standby and self.on_offline()).start()
        print("  Offline: listening only for the wake-up words.")
        if not (self.wake_on and self.wake_ready):
            return "Going offline. I can't hear my name right now, so press Control Alt J to bring me back."
        return "Going offline."

    def wake(self):
        if self.standby:
            self.standby = False
            print("  Awake again.")

    # ---------------------------------------------------------- public
    def trigger(self):
        """Start a turn (from a click or the hotkey). A second trigger while listening ends the recording."""
        self.wake()
        if self.state == "listening":
            self._stop_listening = True
            return
        if self.state == "speaking":
            self.stop_speaking()
            return
        if not self._busy.acquire(blocking=False):
            return
        threading.Thread(target=self._turn, daemon=True).start()

    def announce(self, text):
        """Says something Jarvis brings up by itself (briefing, reminder), after any conversation ends."""
        with self._busy:
            print(f"[{time.strftime('%H:%M:%S')}] jarvis: {text}")
            try:
                self._beep(1320)
                self._say(text)
            finally:
                self.state = "idle"
                self._quiet_until = time.time() + 1.0

    def set_listener(self, mode):
        self.listener = mode
        if self._on_listener_change:
            self._on_listener_change(mode)

    def _understand(self, pcm):
        """Returns the words heard. Google (Indian English) first, then the listener on this laptop."""
        if self.listener == "google":
            try:
                import google_ears
                heard = google_ears.listen(pcm, RATE)
                if heard:
                    return heard
            except Exception as e:
                print("Online listening isn't available:", e)
            print("  (using the listener on this laptop)")
        return self.ears.hear(pcm)

    def set_wake(self, on):
        self.wake_on = on
        if self._on_wake_change:
            self._on_wake_change(on)

    def start_wake_listener(self, threshold=0.8):
        threading.Thread(target=self._wake_loop, args=(threshold,), daemon=True).start()

    def _wake_detector(self, threshold):
        """Returns (make, phrase). make() gives a fresh function: audio block in, True out when the name is heard."""
        import numpy as np
        while self.ears.loading:
            time.sleep(0.3)
        if self.ears.model is not None:
            from vosk import KaldiRecognizer
            # Similar words are listed so they aren't mistaken for the name.
            words = json.dumps(["jarvis", "hey jarvis", "service", "travis", "harvest", "nervous", "charles", "java", "[unk]"])

            wake_words = json.dumps(["wake up jarvis", "jarvis wake up", "wake up", "jarvis", "make up", "service", "travis",
                                     "harvest", "nervous", "charles", "java", "[unk]"])

            def make():
                offline = self.standby
                rec = KaldiRecognizer(self.ears.model, RATE, wake_words if offline else words)
                rec.SetWords(True)

                def heard(block):
                    if not rec.AcceptWaveform(block.astype(np.int16).tobytes()):
                        return False
                    found = json.loads(rec.Result()).get("result", [])
                    if offline:  # "Jarvis" alone isn't enough: it must be "wake up Jarvis" or "Jarvis, wake up"
                        said = " ".join(w["word"] for w in found if w["word"] != "[unk]")
                        return (re.search(r"wake up jarvis|jarvis wake up", said) is not None
                                and any(w["word"] == "jarvis" and w["conf"] >= threshold for w in found))
                    return any(w["word"] == "jarvis" and w["conf"] >= threshold for w in found)
                return heard
            return make, "Jarvis"

        raise RuntimeError("the offline speech model didn't load")

    def _wake_loop(self, threshold):
        """Listens offline for "Jarvis" while Jarvis is idle and the switch is on."""
        try:
            import sounddevice as sd
            make, self.wake_phrase = self._wake_detector(threshold)
        except Exception as e:
            print(f"The wake word is off ({e}). Click the orb or press Ctrl+Alt+J instead.")
            return
        self.wake_ready = True
        print(f'  Wake word is ready: say "{self.wake_phrase}".')
        while True:
            if not self.wake_on or self.state != "idle" or time.time() < self._quiet_until:
                time.sleep(0.25)
                continue
            try:
                offline = self.standby
                heard = make()
                with sd.InputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=1280) as stream:
                    while self.wake_on and self.state == "idle" and self.standby == offline:
                        block, _ = stream.read(1280)
                        if heard(block):
                            break
                    else:
                        continue
                self.trigger()
                time.sleep(0.5)
            except Exception as e:
                print("Wake word listener error:", e)
                time.sleep(3)

    def stop_speaking(self):
        self.speaker.stop()

    # ---------------------------------------------------------- one turn
    def _turn(self):
        follow_up = False
        try:
            got = self._record()
            if got is None:
                self.state = "idle"
                return
            wav, pcm = got
            self.state = "thinking"
            heard = self._understand(pcm)
            reply = self.jarvis.handle_voice(wav, heard, lambda: self.ears.closest_command(pcm))
            print(f"[{time.strftime('%H:%M:%S')}] (voice) jarvis: {reply}")
            if self.jarvis.last_offline and reply.startswith(ACTION_STARTS):
                self._beep(1320)  # simple action done: a quick chime instead of talking
            else:
                self._say(reply)
            follow_up = reply.strip().endswith("?") or self.jarvis.pending is not None
        except Exception as e:
            print("Voice error:", e)
            self._say("Something went wrong with my voice.")
        finally:
            self.state = "idle"
            self.level = 0.0
            self._quiet_until = time.time() + 1.0  # don't wake up from our own voice
            self._busy.release()
        if follow_up:
            self.trigger()

    def _record(self):
        """Records until you stop talking. Returns (WAV bytes, raw PCM), or None if nothing was said."""
        import numpy as np
        import sounddevice as sd

        self._stop_listening = False
        frames, levels = [], []
        spoke = False
        loud = 0
        quiet = 0.0
        with sd.InputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=BLOCK) as stream:
            # The microphone is already open when the beep sounds, so your first word isn't lost.
            self._beep(880)
            waiting = getattr(stream, "read_available", 0)
            if waiting:
                stream.read(waiting)  # throw away the beep itself
            self.state = "listening"
            started = time.time()
            while True:
                block, _ = stream.read(BLOCK)
                frames.append(block.copy())
                rms = float(np.sqrt(np.mean(block.astype(np.float32) ** 2)))
                levels.append(rms)
                self.level = min(rms / 3000.0, 1.0)
                # Background noise = the quietest part so far, so talking straight away still counts as talking.
                real = sorted(x for x in levels if x > 1) or [0.0]  # the mic sends silence while it warms up
                floor = real[len(real) // 10]
                threshold = max(180.0, min(floor * 2.5, 1500.0))
                if rms > threshold:
                    loud += 1
                    spoke = spoke or loud >= 2
                    quiet = 0.0
                else:
                    loud = 0
                    quiet += BLOCK / RATE
                elapsed = time.time() - started
                if self._stop_listening:
                    spoke = max(levels) > 150  # silence would only make the listener invent words
                    break
                if spoke and quiet >= 1.0:
                    break
                if not spoke and elapsed > 6:
                    break
                if elapsed > 15:
                    break
        print(f"  (mic) {len(frames) * BLOCK / RATE:.1f}s, loudest {max(levels):.0f}, background {floor:.0f}")
        self.level = 0.0
        if not spoke:
            print("  (mic) nothing loud enough to be speech")
            return None
        audio = np.concatenate(frames).tobytes()
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(audio)
        if self.save_last:
            try:  # only the latest command, replaced every time; helps find out why something was misheard
                with open(os.path.join(os.path.dirname(WAKE_DIR), "last_command.wav"), "wb") as f:
                    f.write(buf.getvalue())
            except OSError:
                pass
        return buf.getvalue(), audio

    def _say(self, text):
        self.last_reply = text
        self.state = "speaking"
        try:
            self.speaker.say(text)
        finally:
            self.state = "idle"

    @staticmethod
    def _beep(freq):
        try:
            import winsound
            winsound.Beep(freq, 90)
        except Exception:
            pass


def start_hotkey(callback):
    """Ctrl+Alt+J anywhere in Windows starts talking to Jarvis. Uses no extra libraries."""
    def run():
        try:
            import ctypes
            import ctypes.wintypes
            user32 = ctypes.windll.user32
            MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, VK_J, WM_HOTKEY = 0x1, 0x2, 0x4000, 0x4A, 0x0312
            if not user32.RegisterHotKey(None, 1, MOD_ALT | MOD_CONTROL | MOD_NOREPEAT, VK_J):
                print("Ctrl+Alt+J is taken by another app; click the orb instead.")
                return
            msg = ctypes.wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
                if msg.message == WM_HOTKEY:
                    callback()
        except Exception as e:
            print("Hotkey not available:", e)
    threading.Thread(target=run, daemon=True).start()


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def starts_with_windows():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, "Jarvis Laptop")
        return True
    except (ImportError, OSError):
        return False


def set_start_with_windows(on):
    """Turns opening Jarvis at sign-in on or off. Returns the setting as it now is."""
    try:
        import winreg
        exe = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Jarvis.exe")
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, "Jarvis Laptop", 0, winreg.REG_SZ, f'"{exe}"')
            else:
                winreg.DeleteValue(k, "Jarvis Laptop")
    except (ImportError, OSError) as e:
        print("Start with Windows problem:", e)
    return starts_with_windows()


def run_orb(voice, on_quit, on_ready=None, open_window=None):
    """The floating orb window. Runs on the main thread until you choose Quit."""
    import tkinter as tk

    SIZE, LABEL_H = 90, 18
    KEY = "#010203"  # this colour becomes see-through
    root = tk.Tk()
    root.title("Jarvis")
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.config(bg=KEY)
    try:
        root.attributes("-transparentcolor", KEY)
    except tk.TclError:
        pass
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    root.geometry(f"{SIZE}x{SIZE + LABEL_H}+{sw - SIZE - 20}+{sh - SIZE - LABEL_H - 60}")

    c = tk.Canvas(root, width=SIZE, height=SIZE + LABEL_H, bg=KEY, highlightthickness=0)
    c.pack()
    cx = cy = SIZE / 2
    radius = SIZE * 0.36
    c.create_oval(cx - SIZE * 0.47, cy - SIZE * 0.47, cx + SIZE * 0.47, cy + SIZE * 0.47, fill="#041828", outline="#1d6a96")

    n = 150
    golden = math.pi * (3 - math.sqrt(5))
    pts = []
    for i in range(n):
        y = 1 - (i + 0.5) / n * 2
        r = math.sqrt(1 - y * y)
        t = golden * i
        pts.append((math.cos(t) * r, y, math.sin(t) * r))
    shades = ["#0f3a57", "#1d6a96", "#3fa5d8", "#86d9ff", "#e4f6ff"]
    dots = [c.create_oval(0, 0, 0, 0, fill=shades[0], outline="") for _ in pts]
    shade_now = [0] * n
    label = c.create_text(cx, SIZE + LABEL_H / 2 - 2, text="jarvis", fill="#a9e2ff", font=("Consolas", 8))

    anim = {"angle": 0.0, "t": 0.0, "last": time.time()}
    tilt = 0.35
    ct, st = math.cos(tilt), math.sin(tilt)

    shown = {"orb": True}

    def frame():
        hide = voice.standby and voice.state == "idle"
        if hide == shown["orb"]:
            shown["orb"] = not hide
            if hide:
                root.withdraw()
            else:  # woken up, or a reminder is being read out
                root.deiconify()
                root.attributes("-topmost", True)
                root.lift()
        if hide:
            anim["last"] = time.time()
            return root.after(200, frame)
        now = time.time()
        dt = min(now - anim["last"], 0.2)
        anim["last"] = now
        state = voice.state
        speed = {"idle": 0.35, "listening": 0.8, "thinking": 2.6, "speaking": 1.0}.get(state, 0.35)
        anim["angle"] += speed * dt
        anim["t"] += dt
        a, t = anim["angle"], anim["t"]
        ca, sa = math.cos(a), math.sin(a)
        lvl = voice.level
        for i, (px, py, pz) in enumerate(pts):
            x = px * ca + pz * sa
            z = -px * sa + pz * ca
            y = py * ct - z * st
            zz = py * st + z * ct
            if state == "listening":
                rip = 1 + (0.025 + lvl * 0.11) * math.sin(py * 9 + t * 8)
            elif state == "thinking":
                rip = 1 + 0.06 * math.sin(py * 7 - t * 10)
            elif state == "speaking":
                rip = 1 + 0.07 * (math.sin(t * 7) + 1) / 2 * math.sin(px * 5 + t * 4)
            else:
                rip = 1 + 0.015 * math.sin(t * 1.6)
            depth = (zz + 1) / 2
            d = 0.5 + 1.0 * depth
            sx, sy = cx + x * radius * rip, cy + y * radius * rip
            c.coords(dots[i], sx - d, sy - d, sx + d, sy + d)
            s = min(int(depth * len(shades)), len(shades) - 1)
            if s != shade_now[i]:
                c.itemconfigure(dots[i], fill=shades[s])
                shade_now[i] = s
        idle_text = 'say "jarvis"' if (voice.wake_on and voice.wake_ready) else "jarvis"
        c.itemconfigure(label, text=idle_text if state == "idle" else state)
        # Slow down while idle to save CPU (games stay smooth).
        root.after(90 if state == "idle" else 40, frame)

    drag = {"x": 0, "y": 0, "moved": False}

    def press(e):
        drag.update(x=e.x_root, y=e.y_root, moved=False)

    def move(e):
        dx, dy = e.x_root - drag["x"], e.y_root - drag["y"]
        if abs(dx) + abs(dy) > 4:
            drag["moved"] = True
        if drag["moved"]:
            root.geometry(f"+{root.winfo_x() + dx}+{root.winfo_y() + dy}")
            drag.update(x=e.x_root, y=e.y_root)

    def release(_e):
        if not drag["moved"]:
            voice.trigger()

    def quit_all():
        voice.stop_speaking()
        root.destroy()
        on_quit()

    def refresh():  # the desktop window may have changed these switches
        wake_var.set(voice.wake_on)
        online_var.set(voice.listener == "google")
        startup_var.set(starts_with_windows())

    menu = tk.Menu(root, tearoff=0, postcommand=refresh)
    wake_var = tk.BooleanVar(value=voice.wake_on)
    if open_window:
        menu.add_command(label="Open Jarvis window", command=lambda: threading.Thread(target=open_window, daemon=True).start())
    menu.add_command(label="Talk  (Ctrl+Alt+J)", command=voice.trigger)
    menu.add_command(label="Stop talking", command=voice.stop_speaking)
    menu.add_checkbutton(label='Listen for "Jarvis"', variable=wake_var,
                         command=lambda: voice.set_wake(wake_var.get()))
    online_var = tk.BooleanVar(value=voice.listener == "google")
    menu.add_checkbutton(label="Listen online with Google (more accurate)", variable=online_var,
                         command=lambda: voice.set_listener("google" if online_var.get() else "offline"))
    startup_var = tk.BooleanVar(value=starts_with_windows())
    menu.add_checkbutton(label="Start with Windows", variable=startup_var,
                         command=lambda: startup_var.set(set_start_with_windows(startup_var.get())))
    menu.add_separator()
    menu.add_command(label='Go offline (say "wake up Jarvis" to return)', command=voice.go_offline)
    menu.add_command(label="Quit Jarvis", command=quit_all)

    c.bind("<ButtonPress-1>", press)
    c.bind("<B1-Motion>", move)
    c.bind("<ButtonRelease-1>", release)
    c.bind("<Button-3>", lambda e: menu.tk_popup(e.x_root, e.y_root))
    start_hotkey(lambda: root.after(0, voice.trigger))
    wanted = {"quit": False}

    def watch_quit():  # the desktop window asks from another thread; tkinter must be closed from this one
        if wanted["quit"]:
            return quit_all()
        root.after(400, watch_quit)

    if on_ready:
        threading.Thread(target=on_ready, args=(lambda: wanted.update(quit=True),), daemon=True).start()
    watch_quit()
    frame()
    root.mainloop()
