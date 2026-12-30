"""Step 1: a small client for Ollama, the local AI server.

Ollama runs on your PC and answers on http://localhost:11434. Nothing leaves the PC.
This file only knows how to talk to it; WHAT we ask comes in step 3 (challenger.py).

Three calls are used:
    GET  /api/version   is Ollama running?
    GET  /api/tags      which models are installed?
    POST /api/chat      ask a question. With "format" = a JSON schema, Ollama forces
                        the model to answer in exactly that JSON shape (structured outputs).

We still check the answer ourselves (validate()): a small model can put a word
that is not in the list, or forget a field. Then chat_json() asks once more.

Settings come from ollama_settings.json (model, temperature 0, fixed seed...):
temperature 0 + a fixed seed = the same question gives the same answer, as far
as the model allows. Step 3 also caches the answers on disk.

No extra package needed: plain urllib from the Python standard library.

Smoke test (run it after installing Ollama):
    python -m helixa_challenger.ollama_client
    python -m helixa_challenger.ollama_client --model llama3.2:3b
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request

from helixa_challenger.paths import SETTINGS_PATH

DEFAULT_SETTINGS = {
    "ollama_url": "http://localhost:11434",
    "model": "qwen3:4b",
    "fallback_model": "llama3.2:3b",
    "think": False,
    "temperature": 0,
    "seed": 42,
    "num_ctx": 4096,
    "timeout_seconds": 600,
}


class OllamaError(Exception):
    """Base class: something went wrong with Ollama."""


class OllamaUnavailable(OllamaError):
    """Ollama is not running (or not on this address)."""


class OllamaModelMissing(OllamaError):
    """Ollama runs, but the model is not downloaded yet."""


class OllamaBadAnswer(OllamaError):
    """The model answered, but not in the JSON shape we asked for."""


def load_settings(path=SETTINGS_PATH, **overrides):
    """ollama_settings.json on top of the defaults; overrides (e.g. model=...) win if not None."""
    settings = dict(DEFAULT_SETTINGS)
    if path and path.exists():
        settings.update(json.loads(path.read_text(encoding="utf-8")))
    settings.update({k: v for k, v in overrides.items() if v is not None})
    return settings


def _full_name(model):
    """'qwen3' and 'qwen3:latest' are the same model for Ollama."""
    return model if ":" in model else f"{model}:latest"


def http_transport(base_url, timeout):
    """The real connection: one function (method, path, payload) -> dict."""
    def call(method, path, payload=None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(base_url.rstrip("/") + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:          # Ollama answered with an error message
            body = exc.read().decode("utf-8", errors="replace")
            try:
                message = json.loads(body).get("error", body)
            except ValueError:
                message = body
            raise OllamaError(f"HTTP {exc.code}: {message}") from exc
        except (urllib.error.URLError, ConnectionError, TimeoutError) as exc:
            raise OllamaUnavailable(
                f"cannot reach Ollama at {base_url} ({exc}). Is the Ollama app running "
                "(llama icon next to the clock)? Try: ollama serve") from exc
    return call


def validate(answer, schema, where="answer"):
    """Small JSON schema check (type, required, enum, items). Returns a list of problems."""
    problems = []
    kind = schema.get("type")
    checks = {"object": dict, "array": list, "string": str, "boolean": bool}
    if kind in checks and not isinstance(answer, checks[kind]):
        return [f"{where} should be {kind}, got {type(answer).__name__}"]
    if kind in ("number", "integer"):
        if isinstance(answer, bool) or not isinstance(answer, (int, float)):
            return [f"{where} should be a number, got {type(answer).__name__}"]
        if kind == "integer" and not float(answer).is_integer():
            return [f"{where} should be a whole number, got {answer}"]
    if "enum" in schema and answer not in schema["enum"]:
        problems.append(f"{where} = {answer!r} is not one of {schema['enum']}")
    if kind == "object":
        for key in schema.get("required", []):
            if key not in answer:
                problems.append(f"{where} is missing '{key}'")
        for key, sub in schema.get("properties", {}).items():
            if key in answer and answer[key] is not None:
                problems += validate(answer[key], sub, f"{where}.{key}")
    if kind == "array" and "items" in schema:
        for i, item in enumerate(answer):
            problems += validate(item, schema["items"], f"{where}[{i}]")
    return problems


class OllamaClient:
    def __init__(self, settings=None, transport=None):
        self.settings = settings or load_settings()
        self.model = self.settings["model"]
        self.call = transport or http_transport(self.settings["ollama_url"], self.settings["timeout_seconds"])
        self._think_supported = True

    def version(self):
        return self.call("GET", "/api/version").get("version", "?")

    def list_models(self):
        return sorted(m.get("name") or m.get("model") for m in self.call("GET", "/api/tags").get("models", []))

    def has_model(self, model=None):
        return _full_name(model or self.model) in {_full_name(m) for m in self.list_models()}

    def check(self):
        """Raise a clear error if Ollama is off or the model is missing. Returns the version."""
        version = self.version()
        if not self.has_model():
            raise OllamaModelMissing(
                f"model {self.model} is not installed. Run in PowerShell: ollama pull {self.model}"
                f"   (installed: {', '.join(self.list_models()) or 'none'})")
        return version

    def _chat(self, messages, schema):
        payload = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "format": schema,
            "options": {k: self.settings[k] for k in ("temperature", "seed", "num_ctx")},
        }
        if self._think_supported and self.settings.get("think") is not None:
            payload["think"] = self.settings["think"]
        try:
            return self.call("POST", "/api/chat", payload)
        except OllamaError as exc:
            # Models without a "thinking" mode (e.g. llama3.2) refuse the think option: drop it once.
            if "think" in payload and "think" in str(exc).lower() and not isinstance(exc, OllamaUnavailable):
                self._think_supported = False
                payload.pop("think")
                return self.call("POST", "/api/chat", payload)
            raise

    def chat_json(self, system, user, schema, retries=1):
        """Ask one question and get back a dict that matches schema (or raise OllamaBadAnswer).

        Returns (answer_dict, info) where info has the seconds and the number of tokens.
        """
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        last_problem = ""
        for attempt in range(retries + 1):
            start = time.perf_counter()
            raw = self._chat(messages, schema)
            seconds = time.perf_counter() - start
            content = (raw.get("message") or {}).get("content", "")
            try:
                answer = json.loads(content)
            except ValueError:
                last_problem = f"not valid JSON: {content[:200]!r}"
            else:
                problems = validate(answer, schema)
                if not problems:
                    return answer, {"seconds": round(seconds, 1), "attempts": attempt + 1,
                                    "tokens_out": raw.get("eval_count"), "model": self.model}
                last_problem = "; ".join(problems[:5])
            # second try: show the model what was wrong
            messages = messages[:2] + [
                {"role": "assistant", "content": content},
                {"role": "user", "content": f"Your answer was rejected: {last_problem}. "
                                            "Answer again with valid JSON that follows the schema exactly."}]
        raise OllamaBadAnswer(f"{self.model}: {last_problem}")


# ---------------------------------------------------------------- smoke test
SMOKE_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["accept", "challenge"]},
        "reason": {"type": "string"},
        "question_to_manager": {"type": "string"},
    },
    "required": ["verdict", "reason", "question_to_manager"],
}
SMOKE_SYSTEM = ("You are a management controller in an aerospace machining plant. "
                "You review the budget a cost center manager sent back. Answer in JSON only.")
SMOKE_USER = ("Account 625100 Travel. Actual 2026: 40,000 EUR. Budget 2027 proposed by the manager: "
              "54,000 EUR (+35%). Manager's comment: 'more customer visits'. "
              "Sales volumes 2027 are planned flat. Should the controller accept or challenge this line?")


def smoke_test(client):
    print(f"1/3 Ollama server ... ", end="", flush=True)
    print(f"OK, version {client.version()}")
    print(f"2/3 model {client.model} ... ", end="", flush=True)
    client.check()
    print("installed")
    print("3/3 one budget question (on a PC without graphics card the first answer can take 1-3 minutes) ...")
    answer, info = client.chat_json(SMOKE_SYSTEM, SMOKE_USER, SMOKE_SCHEMA)
    print(json.dumps(answer, indent=2, ensure_ascii=False))
    print(f"answered in {info['seconds']} s, {info['attempts']} attempt(s), {info['tokens_out']} tokens")
    if answer["verdict"] != "challenge":
        print("Note: the model accepted a +35% with a vague comment. Fine for a smoke test; "
              "steps 2-3 give it much more context.")
    return answer, info


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Phase 5 step 1: check that Ollama and the model work.")
    parser.add_argument("--model", help="try another model, e.g. llama3.2:3b")
    args = parser.parse_args()
    client = OllamaClient(load_settings(model=args.model))
    try:
        smoke_test(client)
    except OllamaError as exc:
        print(f"\nPROBLEM: {exc}")
        sys.exit(1)
    print("\nStep 1 OK: Ollama answers in JSON.")
