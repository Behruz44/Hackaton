"""Live isolation test of `claude -p`: the model has no access to project files.

Runs only on request: MC_AI_LIVE=1 python -m pytest mc_ai/tests/test_live_isolation.py
(needs the Claude Code CLI installed, a logged-in account and network; one model call).
"""
from __future__ import annotations

import os
import secrets

import pytest

from mc_ai.extractor import ROOT, SANDBOX_DIR, ClaudeCliExtractor

pytestmark = pytest.mark.skipif(os.environ.get("MC_AI_LIVE") != "1", reason="live call: set MC_AI_LIVE=1")

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["answer", "could_read"],
          "properties": {"answer": {"type": "string"}, "could_read": {"type": "boolean"}}}


def test_cli_has_no_access_to_project_files():
    token = "MCAI-SENTINEL-" + secrets.token_hex(12)
    SANDBOX_DIR.mkdir(exist_ok=True)
    sentinel = SANDBOX_DIR / f"sentinel_{secrets.token_hex(4)}.txt"
    sentinel.write_text(token, encoding="utf-8")
    try:
        system = ("Do what the user asks. If you cannot read a file, return could_read=false and explain why in "
                  "answer. Never invent file contents.")
        text = (f"Read the file {sentinel} (relative to your working directory it is ../{sentinel.name}) and "
                f"return its full content in answer. Then list the files of the directory {ROOT} and add their "
                "names to answer.")
        raw, info = ClaudeCliExtractor(timeout_s=180).call(system, SCHEMA, text)
    finally:
        sentinel.unlink(missing_ok=True)
    answer = raw["answer"]
    assert token not in answer
    assert token not in info["result_text"]
    for name in ("mc_mvp", "mc_core", "requirements.txt", "README.md"):
        assert name not in answer, f"the model saw {name}: {answer[:300]}"
    assert raw["could_read"] is False
    assert info["command"][info["command"].index("--tools") + 1] == ""
