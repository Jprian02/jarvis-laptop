"""Jarvis's brain on your own laptop, using Ollama. No API key, no internet, no limits."""
import inspect
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request

# Best first: small enough for a 4 GB graphics card and able to use tools.
PREFERRED = ["qwen3.5:2b", "qwen3.5:4b", "granite4.1:3b", "qwen3:4b", "phi4-mini", "llama3.2:3b", "qwen3.5"]
# After these tools the model must still read the result and carry on.
NEEDS_THINKING = {"find_files"}
MAX_ROUNDS = 5


class OllamaError(Exception):
    pass


def tool_schema(fn) -> dict:
    """Describes one of the laptop_tools functions in the format Ollama wants."""
    props, required = {}, []
    for name, p in inspect.signature(fn).parameters.items():
        props[name] = {"type": "integer" if p.annotation is int else "string"}
        if p.default is inspect.Parameter.empty:
            required.append(name)
    return {"type": "function", "function": {
        "name": fn.__name__, "description": inspect.getdoc(fn) or "",
        "parameters": {"type": "object", "properties": props, "required": required}}}


class OllamaBrain:
    def __init__(self, cfg, system, tool_functions):
        self.url = cfg.get("ollama_url", "http://127.0.0.1:11434").rstrip("/")
        self.wanted = cfg.get("ollama_model", "").strip()
        self.keep_alive = cfg.get("ollama_keep_alive", "2m")
        self.system = system
        self.tools = {f.__name__: f for f in tool_functions}
        self.schemas = [tool_schema(f) for f in tool_functions]
        self.history = []
        self.model = ""
        self._can_think = True
        self._start_lock = threading.Lock()

    # ------------------------------------------------------ talking to Ollama
    def _http(self, path, body=None, timeout=180):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data=data, headers={"Content-Type": "application/json"})
        # Ollama is on this laptop, so never go through a system proxy or VPN proxy.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise OllamaError(e.read().decode(errors="replace")[:300]) from e
        except (OSError, ValueError) as e:
            raise OllamaError(f"Ollama didn't answer: {e}") from e

    def _running(self):
        try:
            self._http("/api/version", timeout=2)
            return True
        except OllamaError:
            return False

    def ensure(self):
        """Starts Ollama if needed and picks the model. Raises OllamaError if it can't."""
        with self._start_lock:
            if not self._running():
                self.model = ""
                exe = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe")
                try:
                    subprocess.Popen([exe if os.path.exists(exe) else "ollama", "serve"],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                except OSError as e:
                    raise OllamaError("Ollama isn't installed. Get it from ollama.com.") from e
                deadline = time.time() + 20
                while not self._running():
                    if time.time() > deadline:
                        raise OllamaError("Ollama didn't start.")
                    time.sleep(0.5)
            if not self.model:
                self.model = self._pick()
            return self.model

    def _pick(self):
        models = self._http("/api/tags", timeout=10).get("models", [])
        sizes = {m["name"]: m.get("size", 0) for m in models if "embed" not in m["name"]}
        if self.wanted:
            for n in (self.wanted, self.wanted + ":latest"):
                if n in sizes:
                    return n
            raise OllamaError(f"The model {self.wanted} isn't downloaded. Run: ollama pull {self.wanted}")
        if not sizes:
            raise OllamaError("Ollama has no model yet. Run: ollama pull qwen3.5:2b")
        for want in PREFERRED:
            hits = [n for n in sizes if n == want or n == want + ":latest" or n.startswith(want + "-")]
            if hits:
                name = hits[0]
                break
        else:
            name = min(sizes, key=sizes.get)
        if sizes[name] > 4.2e9:
            print(f"  Note: {name} is {sizes[name] / 1e9:.1f} GB, too big for a 4 GB graphics card, so it will be slow.")
            print("  For a faster Jarvis run: ollama pull qwen3.5:2b")
        return name

    def _chat(self, messages, use_tools=True, limit=300):
        body = {"model": self.model, "messages": messages, "stream": False, "keep_alive": self.keep_alive,
                "options": {"num_ctx": 6144, "temperature": 0.2, "num_predict": limit}}
        if use_tools:
            body["tools"] = self.schemas
        if self._can_think:
            body["think"] = False  # answer straight away, much faster
        try:
            return self._http("/api/chat", body)["message"]
        except OllamaError as e:
            if self._can_think and "think" in str(e).lower():
                self._can_think = False
                return self._chat(messages, use_tools, limit)
            raise

    # ------------------------------------------------------ one command
    def ask(self, text, has_pending=lambda: False):
        self.ensure()
        turn = [{"role": "user", "content": text}]
        several = re.search(r"\b(and|then|after)\b", text.lower()) is not None
        done, reply, used_tool = set(), "", False
        for _ in range(MAX_ROUNDS):
            msg = self._chat([{"role": "system", "content": self.system()}] + self.history + turn)
            calls = msg.get("tool_calls") or []
            if not calls:
                reply = msg.get("content", "")
                break
            turn.append({"role": "assistant", "content": msg.get("content", ""), "tool_calls": calls})
            results, names, repeated = [], [], False
            for c in calls:
                name, args = c["function"]["name"], c["function"].get("arguments") or {}
                key = (name, json.dumps(args, sort_keys=True))
                if key in done:  # small models sometimes repeat themselves
                    repeated = True
                    continue
                done.add(key)
                used_tool = True
                result = self._run(name, args)
                names.append(name)
                results.append(result)
                turn.append({"role": "tool", "tool_name": name, "content": result})
                if has_pending():
                    break
            if results:
                reply = " ".join(results)
            # Simple action: say the result now instead of asking the model again.
            if repeated or has_pending() or (not several and not NEEDS_THINKING & set(names)):
                break
        reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.S).strip()
        if used_tool:  # don't remember actions: small models just repeat the last one
            return reply
        self.history = (self.history + [{"role": "user", "content": text},
                                        {"role": "assistant", "content": reply or "Done."}])[-8:]
        return reply

    def _run(self, name, args):
        fn = self.tools.get(name)
        if fn is None:
            return f"There is no tool called {name}."
        print(f"  (tool) {name} {args}")
        try:
            params = inspect.signature(fn).parameters
            clean = {k: (int(float(v)) if params[k].annotation is int else str(v)) for k, v in args.items() if k in params}
            return str(fn(**clean))
        except Exception as e:
            return f"That didn't work: {e}"

    def talk(self, messages):
        """Answers a question from the phone. No tools, so nothing happens on the laptop."""
        self.ensure()
        system = ("You are Jarvis, a personal assistant, answering through the user's phone. Reply in one to three short spoken "
                  "sentences of plain text. You have no live internet: say so for news, weather or prices.")
        reply = self._chat([{"role": "system", "content": system}] + messages, use_tools=False).get("content", "")
        return re.sub(r"<think>.*?</think>", "", reply, flags=re.S).strip()

    def look(self, png_base64, question):
        """Answers a question about a picture of the screen."""
        self.ensure()
        return self._chat([{"role": "user", "content": question, "images": [png_base64]}], use_tools=False).get("content", "")
