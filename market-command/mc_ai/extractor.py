"""Extraction interface and its implementations.

ClaudeCliExtractor (live `claude -p` call), RecordedExtractor (recorded model answers from data/ai_recorded/),
ManualExtractor (fields entered by the specialist).

All of them return the same result: accepted fields and rejected fields with reasons (mc_ai.fields). mc_ai never
produces EV statuses: the AI extracts, rules decide, a person confirms.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from . import fields, prompt

Json = dict[str, Any]

ROOT = Path(__file__).resolve().parents[1]
RECORDED_DIR = ROOT / "data" / "ai_recorded"
SANDBOX_DIR = ROOT / ".mc_ai_tmp"
DEFAULT_TIMEOUT_S = 240


class ExtractorUnavailableError(RuntimeError):
    """Live extraction is impossible.

    Causes: no CLI, not logged in, no network, timeout, CLI error, or an empty or non-JSON answer. `code` is the
    machine reason (no_cli | no_login | no_network | timeout | cli_error | empty_answer | bad_answer);
    `message_ru` is the interface text.
    """

    def __init__(self, code: str, message_ru: str) -> None:
        """Store the machine code and the interface message."""
        super().__init__(f"{code}: {message_ru}")
        self.code, self.message_ru = code, message_ru


class RecordNotFoundError(LookupError):
    """No recorded model answer for this task, input and prompt."""


def sha256_text(text: str) -> str:
    """Return the sha256 hex digest of the UTF-8 text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_model_json(text: str) -> Any:  # noqa: ANN401 - any JSON value
    """Parse a model answer with Decimal only (no float), as the EV contract requires for numbers."""
    return json.loads(text, parse_float=Decimal)


def answer_sha256(raw: object, info: Json) -> str:
    """Return the sha256 of the answer the fields came from.

    That is the verbatim model answer (live, recorded) or, for manual input, the canonical JSON of the entered
    items.
    """
    text = info.get("result_text")
    if not isinstance(text, str):
        text = json.dumps(raw, ensure_ascii=False, sort_keys=True, default=str)
    return sha256_text(text)


def _doc_meta_key(meta: Json) -> Json:
    return {k: meta.get(k) for k in ("doc_id", "company_id", "company_name", "kind")}


def system_prompt(task: str, meta: Json | None) -> str:
    """Return the system prompt of the task (document | claims)."""
    return prompt.document_system_prompt(meta or {}) if task == "document" else prompt.claims_system_prompt()


def answer_schema(task: str) -> Json:
    """Return the JSON schema of the model answer for the task."""
    return prompt.DOCUMENT_SCHEMA if task == "document" else prompt.CLAIMS_SCHEMA


def prompt_sha256(task: str, meta: Json | None) -> str:
    """Return the sha256 of the system prompt and the answer schema."""
    return sha256_text(system_prompt(task, meta) + "\n" + prompt.schema_json(answer_schema(task)))


def record_key(task: str, text: str, meta: Json | None) -> str:
    """Return the record key: task, prompt version and sha256, input sha256, and the prompt metadata."""
    obj = {"task": task, "prompt_version": prompt.version(task), "prompt_sha256": prompt_sha256(task, meta),
           "input_sha256": sha256_text(text), "meta": _doc_meta_key(meta) if meta else None}
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


class Extractor:
    """extract_document(text, meta) gives document fields per the EV schema; extract_claims(text) gives claims."""

    source = "manual"  # value of `source` in the EV schema: manual | ai_recorded | ai_live
    require_quote = True

    # implementations return the raw answer ({"items": [...]} or {"claims": [{"items": [...]}]}) and call info
    def _raw_document(self, text: str, meta: Json) -> tuple[Any, Json]:
        raise NotImplementedError

    def _raw_claims(self, text: str) -> tuple[Any, Json]:
        raise NotImplementedError

    def extract_document(self, text: str, meta: Json) -> Json:
        """Extract the fields of one document and check them against the text."""
        raw, info = self._raw_document(text, meta)
        items = raw.get("items") if isinstance(raw, dict) else None
        accepted, rejected = fields.check_items(items, text, target="document", kind=meta["kind"],
                                                require_quote=self.require_quote)
        return {"task": "document", "doc_id": meta["doc_id"], "meta": meta, "source": self.source,
                "input_sha256": sha256_text(text), "prompt_version": info.get("prompt_version"),
                "model": info.get("model"), "answer_sha256": answer_sha256(raw, info), "accepted": accepted,
                "rejected": rejected, "call": info}

    def extract_claims(self, text: str) -> Json:
        """Extract the claims of a statement and check them against the text."""
        raw, info = self._raw_claims(text)
        claims = []
        for i, c in enumerate(raw.get("claims", []) if isinstance(raw, dict) else []):
            items = c.get("items") if isinstance(c, dict) else None
            acc, rej = fields.check_items(items, text, target="claim", require_quote=self.require_quote)
            claims.append({"index": i, "accepted": acc, "rejected": rej})
        return {"task": "claims", "source": self.source, "input_sha256": sha256_text(text),
                "prompt_version": info.get("prompt_version"), "model": info.get("model"),
                "answer_sha256": answer_sha256(raw, info), "claims": claims, "call": info}


# ---------------------------------------------------------------- ClaudeCliExtractor

def cli_command(system: str, schema: Json, model: str | None = None, exe: str = "claude") -> list[str]:
    """Return the `claude -p` command line.

    Flags checked against `claude --help` of version 2.1.334; the final command is documented in docs/ai/MC_AI.md.
    """
    cmd = [exe, "-p",
           "--output-format", "json",
           "--json-schema", prompt.schema_json(schema),
           "--system-prompt", system,
           "--tools", "",                # built-in tools disabled: no file reads, commands or web access
           "--strict-mcp-config",        # MCP servers only from --mcp-config, which is not given: no MCP
           "--setting-sources", "",      # user, project and local settings are not loaded
           "--disable-slash-commands",   # skills and commands disabled
           "--no-session-persistence"]   # the session is not saved to disk
    if model:
        cmd += ["--model", model]
    return cmd


_LOGIN_MARKERS = ("not logged in", "login", "authentication", "unauthorized", "401", "invalid api key", "oauth",
                  "credential")
_NETWORK_MARKERS = ("enotfound", "econnrefused", "econnreset", "etimedout", "network", "fetch failed",
                    "getaddrinfo", "connection error", "unable to connect")


def _classify_failure(rc: int | None, stdout: str, stderr: str) -> ExtractorUnavailableError:
    blob = f"{stdout}\n{stderr}".lower()
    if any(s in blob for s in _LOGIN_MARKERS):
        return ExtractorUnavailableError("no_login", "Claude Code CLI: нет входа в аккаунт")
    if any(s in blob for s in _NETWORK_MARKERS):
        return ExtractorUnavailableError("no_network", "Claude Code CLI: нет сети")
    tail = (stderr or stdout).strip().splitlines()[-1:] or [""]
    return ExtractorUnavailableError("cli_error", f"Claude Code CLI завершился с кодом {rc}: {tail[0][:300]}")


def _redacted_command(cmd: list[str], system: str) -> list[str]:
    """Return the command for the record: executable name without path, prompt and schema replaced by tags."""
    def tag(a: str) -> str:
        if a == system:
            return "<system prompt>"
        return "<schema>" if a.startswith("{") else a
    return [Path(cmd[0]).stem.lower()] + [tag(a) for a in cmd[1:]]


def _model_text(envelope: Json) -> str:
    """Return the model answer text from the CLI envelope (the structured answer when the text is not JSON)."""
    result = envelope.get("result")
    text = result if isinstance(result, str) else ""
    if not text.strip().startswith("{") and envelope.get("structured_output") is not None:
        # structured answer only: numbers become strings, which mc_ai.textcheck.to_decimal accepts
        text = json.dumps(envelope["structured_output"], ensure_ascii=False, default=str)
    return text


class ClaudeCliExtractor(Extractor):
    """Live extraction: one `claude -p` call per document or statement."""

    source = "ai_live"

    def __init__(self, model: str | None = None, timeout_s: int = DEFAULT_TIMEOUT_S, exe: str | None = None) -> None:
        """Use the given model (account default when None), timeout and CLI executable (from PATH when None)."""
        self.model, self.timeout_s = model, timeout_s
        self.exe = exe or shutil.which("claude")

    def available(self) -> bool:
        """Return True when the CLI executable was found."""
        return bool(self.exe)

    def _run(self, cmd: list[str], text: str) -> tuple[subprocess.CompletedProcess[str], float]:
        """Run the CLI in an empty temporary directory inside the project; the directory is removed afterwards."""
        SANDBOX_DIR.mkdir(exist_ok=True)
        work = SANDBOX_DIR / uuid.uuid4().hex
        work.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE_CODE_")}
        env["TEMP"] = env["TMP"] = env["TMPDIR"] = str(work)
        t0 = time.monotonic()
        try:
            # the command is built by cli_command from constants; the document goes through stdin only
            proc = subprocess.run(cmd, input=text, capture_output=True, text=True, encoding="utf-8",  # noqa: S603
                                  cwd=work, env=env, timeout=self.timeout_s, check=False)
        except subprocess.TimeoutExpired:
            msg = "timeout"
            raise ExtractorUnavailableError(msg, f"Claude Code CLI не ответил за {self.timeout_s} с") from None
        except OSError as exc:
            msg = "no_cli"
            raise ExtractorUnavailableError(msg, f"Claude Code CLI не запускается: {exc}") from None
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return proc, round(time.monotonic() - t0, 3)

    @staticmethod
    def _envelope(proc: subprocess.CompletedProcess[str]) -> Json:
        """Return the CLI JSON envelope of a finished call; raise ExtractorUnavailableError on any failure."""
        if proc.returncode != 0:
            raise _classify_failure(proc.returncode, proc.stdout, proc.stderr)
        if not (proc.stdout or "").strip():
            msg = "empty_answer"
            raise ExtractorUnavailableError(msg, "Claude Code CLI вернул пустой ответ")
        try:
            envelope = json.loads(proc.stdout, parse_float=Decimal)
        except json.JSONDecodeError:
            msg = "bad_answer"
            raise ExtractorUnavailableError(msg, "ответ Claude Code CLI не в формате JSON") from None
        if not isinstance(envelope, dict):
            msg = "bad_answer"
            raise ExtractorUnavailableError(msg, "ответ Claude Code CLI не JSON-объект")
        if envelope.get("is_error") or envelope.get("subtype") != "success":
            raise _classify_failure(proc.returncode, str(envelope.get("result")), proc.stderr)
        return envelope

    def call(self, system: str, schema: Json, text: str, *, task: str = "document") -> tuple[Json, Json]:
        """Make one call: text through stdin, JSON answer. Raises ExtractorUnavailableError on any CLI failure."""
        if not self.exe:
            msg = "no_cli"
            raise ExtractorUnavailableError(msg, "Claude Code CLI (claude) не найден в PATH")
        cmd = cli_command(system, schema, self.model, self.exe)
        started = datetime.now(UTC)
        proc, elapsed = self._run(cmd, text)
        envelope = self._envelope(proc)
        result_text = _model_text(envelope)
        if not result_text.strip():
            msg = "empty_answer"
            raise ExtractorUnavailableError(msg, "модель вернула пустой ответ")
        try:
            raw = parse_model_json(result_text)
        except json.JSONDecodeError:
            msg = "bad_answer"
            raise ExtractorUnavailableError(msg, "ответ модели не в формате JSON") from None
        if not isinstance(raw, dict):
            msg = "bad_answer"
            raise ExtractorUnavailableError(msg, "ответ модели не JSON-объект")
        models = sorted((envelope.get("modelUsage") or {}).keys())
        info = {"prompt_version": prompt.version(task), "model": models[0] if len(models) == 1 else models,
                "requested_model": self.model, "started_utc": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "elapsed_s": elapsed, "cli_duration_ms": envelope.get("duration_ms"),
                "command": _redacted_command(cmd, system), "result_text": result_text,
                "session_id": envelope.get("session_id"), "cli_stdout": proc.stdout}
        return raw, info

    def _raw_document(self, text: str, meta: Json) -> tuple[Any, Json]:
        return self.call(system_prompt("document", meta), answer_schema("document"), text, task="document")

    def _raw_claims(self, text: str) -> tuple[Any, Json]:
        return self.call(system_prompt("claims", None), answer_schema("claims"), text, task="claims")


# ---------------------------------------------------------------- RecordedExtractor

class RecordedExtractor(Extractor):
    """Model answers recorded by `python -m mc_ai.record`. One input gives one output (lookup by record key)."""

    source = "ai_recorded"

    def __init__(self, directory: Path | str = RECORDED_DIR) -> None:
        """Read records from the given directory."""
        self.directory = Path(directory)

    def _find(self, task: str, text: str, meta: Json | None) -> Json:
        key = record_key(task, text, meta)
        path = self.directory / f"{key}.json"
        if not path.exists():
            msg = f"no record for task {task}, input sha256 {sha256_text(text)}, prompt {prompt.version(task)}"
            raise RecordNotFoundError(msg)
        rec: Json = json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)
        if (rec["input_sha256"] != sha256_text(text) or rec["prompt_version"] != prompt.version(task)
                or rec["prompt_sha256"] != prompt_sha256(task, meta)):
            msg = f"record {path.name} does not match the input"
            raise RecordNotFoundError(msg)
        return rec

    @staticmethod
    def _info(rec: Json) -> Json:
        return {"prompt_version": rec["prompt_version"], "model": rec["model"], "recorded_utc": rec["recorded_utc"],
                "record_key": rec["record_key"], "result_text": rec["model_result_text"]}

    def _raw_document(self, text: str, meta: Json) -> tuple[Any, Json]:
        rec = self._find("document", text, meta)
        return parse_model_json(rec["model_result_text"]), self._info(rec)

    def _raw_claims(self, text: str) -> tuple[Any, Json]:
        rec = self._find("claims", text, None)
        return parse_model_json(rec["model_result_text"]), self._info(rec)


# ---------------------------------------------------------------- ManualExtractor

class ManualExtractor(Extractor):
    """Fields entered by the specialist in the same format {path, value, unit?, label?, quote?}.

    The quote is optional; when present it is checked exactly like a model quote.
    """

    source = "manual"
    require_quote = False

    def __init__(self, document_items: list[Any] | None = None, claims: list[Any] | None = None) -> None:
        """Use the given document items and claims (lists of items)."""
        self.document_items, self.claims = document_items or [], claims or []

    def _raw_document(self, text: str, meta: Json) -> tuple[Any, Json]:  # noqa: ARG002 - interface
        return {"items": self.document_items}, {"prompt_version": None, "model": None}

    def _raw_claims(self, text: str) -> tuple[Any, Json]:  # noqa: ARG002 - interface
        return {"claims": [{"items": c} for c in self.claims]}, {"prompt_version": None, "model": None}


# ---------------------------------------------------------------- live mode with fallback to recorded

class FallbackExtractor(Extractor):
    """Live call; on ExtractorUnavailableError the result has an explicit `fallback` and recorded answers are used."""

    def __init__(self, live: ClaudeCliExtractor | None = None, recorded: RecordedExtractor | None = None) -> None:
        """Use the given live and recorded extractors (defaults when None)."""
        self.live, self.recorded = live or ClaudeCliExtractor(), recorded or RecordedExtractor()

    def extract_document(self, text: str, meta: Json) -> Json:
        """Extract live; on failure use the recorded answer and say why in `fallback`."""
        try:
            out = self.live.extract_document(text, meta)
            out["fallback"] = None
        except ExtractorUnavailableError as exc:
            out = self.recorded.extract_document(text, meta)
            out["fallback"] = {"code": exc.code, "message_ru": exc.message_ru, "mode": "ai_recorded"}
        return out

    def extract_claims(self, text: str) -> Json:
        """Extract live; on failure use the recorded answer and say why in `fallback`."""
        try:
            out = self.live.extract_claims(text)
            out["fallback"] = None
        except ExtractorUnavailableError as exc:
            out = self.recorded.extract_claims(text)
            out["fallback"] = {"code": exc.code, "message_ru": exc.message_ru, "mode": "ai_recorded"}
        return out


def get_extractor(mode: str = "auto", **kw: Any) -> Extractor:  # noqa: ANN401 - constructor arguments
    """Return the extractor of the mode: live | recorded | manual | auto (live with fallback to recorded)."""
    if mode == "live":
        return ClaudeCliExtractor(**kw)
    if mode == "recorded":
        return RecordedExtractor(**kw)
    if mode == "manual":
        return ManualExtractor(**kw)
    if mode == "auto":
        return FallbackExtractor()
    msg = f"unknown mode {mode!r}"
    raise ValueError(msg)
