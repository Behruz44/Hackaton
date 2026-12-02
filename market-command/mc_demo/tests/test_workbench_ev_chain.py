"""End-to-end chain in the product for companies A, B and C, over HTTP, without network.

signal (overview row of the pair) → «Почему изменилась цена» (F4) with «Объяснения компаний» → «Проверить
утверждение» (F5, link from F4) → «Проверить документы» (EV, link from the F4 block) → «Дело» (F7).

Checked: EV statuses and reason codes on the pages, journal entries (function, params, result sha256) and the EV
section of the case file and its report. Each company runs on its own server with its own journal.
"""
from __future__ import annotations

import html
import json
import re
import socket
import threading
from typing import TYPE_CHECKING, Any
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import ProxyHandler, build_opener

import pytest

from mc_demo.serve import make_server
from mc_demo.views import State
from mc_mvp import evidence_view
from mc_mvp.provenance import sha256_obj

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

CASE = "ev_case_three_companies_v1"
CASE_PATH = f"data/synthetic/{CASE}/case.json"
# company: (company status, {claim: (status, reason codes of its checks)}) — CASE_PACK expectations
CHAIN = {
    "A": ("supported", {"A-C1": ("supported", ["within_claim"]), "A-C2": ("supported", ["within_claim"])}),
    "B": ("contradicted", {"B-C1": ("contradicted", ["outside_claim"]), "B-C2": ("supported", ["within_claim"])}),
    "C": ("insufficient_data", {"C-C1": ("insufficient_data", ["period_mismatch"]),
                                "C-C2": ("insufficient_data", ["geography_mismatch"])}),
}
LOCAL = ("127.0.0.1", "localhost")
HERO = {"supported": "result", "contradicted": "alarm", "insufficient_data": "refusal"}


@pytest.fixture
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """No network: any connection to a host other than this machine fails the test."""
    real = socket.socket.connect

    def connect(self: socket.socket, address: Any) -> Any:
        host = address[0] if isinstance(address, tuple) else address
        assert host in LOCAL, f"network access during the chain test: {address!r}"
        return real(self, address)
    monkeypatch.setattr(socket.socket, "connect", connect)


@pytest.fixture
def server(tmp_path: Path, offline: None) -> Iterator[tuple[State, Any]]:  # noqa: ARG001 - offline is a guard
    state = State(journal_path=tmp_path / "runs.jsonl")
    srv = make_server(state, 0, quiet=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    opener = build_opener(ProxyHandler({}))
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    def get(path: str) -> tuple[int, dict[str, str], str]:
        try:
            with opener.open(base + path, timeout=120) as r:
                return r.status, dict(r.headers), r.read().decode("utf-8").replace("<wbr>", "")
        except HTTPError as e:
            return e.code, dict(e.headers), e.read().decode("utf-8")
    yield state, get
    srv.shutdown()
    srv.server_close()


def link(body: str, go: str, extra: str = "") -> str:
    found = re.findall(rf'<a class="go" data-go="{go}"{extra}[^>]* href="([^"]+)"', body)
    assert found, go
    return html.unescape(found[0])


def wq(href: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(href).query).items() if k.startswith("w.")}


def ok(get: Any, href: str) -> str:
    code, _, body = get(href)
    assert code == 200, (href, body[:300])
    return str(body)


def journal(state: State) -> list[dict[str, Any]]:
    assert state.journal is not None
    return [json.loads(x) for x in state.journal.path.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("company", sorted(CHAIN))
def test_chain_signal_to_case(server: tuple[State, Any], company: str) -> None:  # noqa: PLR0915 - one long chain
    state, get = server
    company_status, claims = CHAIN[company]
    adds: list[str] = []

    # 1. signal: overview row of the pair → «Исследовать эту пару»
    overview = ok(get, "/?screen=workbench&w.fn=overview")
    assert '<tr data-pair="bread_flour1"' in overview
    f4 = link(overview, "inv", ' data-pair="bread_flour1"')
    assert wq(f4) == {"w.fn": "inv", "w.pair": "bread_flour1", "w.len": "12", "w.end": "2026-10"}

    # 2. «Почему изменилась цена» (F4) with the block «Объяснения компаний»
    inv = ok(get, f4)
    assert "Объяснения компаний" in inv
    doc = evidence_view.explanations("bread_flour1", "2025-10", "2026-10")
    comp = next(c for c in doc["cases"][0]["companies"] if c["company_id"] == company)
    assert comp["status"] == company_status
    assert html.escape(comp["status_label_ru"]) in inv
    assert {c["claim_id"]: c["status"] for c in comp["claims"]} == {k: v[0] for k, v in claims.items()}
    adds.append(link(inv, "case-add"))

    # 3. «Проверить утверждение» (F5) from F4: the specialist completes direction, magnitude and unit
    f5 = link(inv, "claim") + "&w.c.direction=up&w.c.magnitude=10&w.c.unit=percent"
    claim_page = ok(get, f5)
    assert re.search(r'<div class="hero (result|refusal|alarm)', claim_page)
    adds.append(link(claim_page, "case-add"))

    # 4. «Проверить документы» (EV) from the F4 block: case and company chosen; every claim of the company
    ev_href = next(h for h in (html.unescape(x) for x in re.findall(r'<a class="go" data-go="ev" href="([^"]+)"', inv))
                   if wq(h).get("w.e.co") == company)
    assert wq(ev_href) == {"w.fn": "ev", "w.e.case": CASE, "w.e.co": company}
    ev_page = ok(get, ev_href)
    assert f'<div class="hero {HERO[company_status]} small">' in ev_page
    for claim_id, (status, codes) in claims.items():
        body = ok(get, f"{ev_href}&w.e.claim={claim_id}")
        result = evidence_view.run_claim(CASE_PATH, claim_id)
        assert result["status"] == status
        assert [ch["reason_code"] for ch in result["checks"]] == codes
        assert html.escape(result["status_label_ru"]) in body
        for code in codes:
            assert f"<code>{code}</code>" in body
        adds.append(link(body, "case-add"))

    # 5. «Дело»: every step added by plain links; the case is built from this server's journal only
    for add in adds:
        ok(get, add)
    code, _, raw = get("/case.json")
    assert code == 200
    bundle = json.loads(raw)
    assert bundle["status"] == "ok"
    fns = [s["fn"] for s in bundle["steps"]]
    assert fns == ["investigate.run", "claims_live.check", *["evidence.check_claim"] * len(claims)]
    ev_steps = [s for s in bundle["steps"] if s["fn"] == "evidence.check_claim"]
    for step, (claim_id, (status, codes)) in zip(ev_steps, claims.items(), strict=True):
        assert step["request"] == {"case_path": CASE_PATH, "claim_id": claim_id}
        assert step["status"] == status
        values = {k["label"]: k["value"] for k in step["key_numbers"]}
        assert values["утверждение"] == claim_id
        assert [v for k, v in values.items() if k.endswith("код причины")] == codes
        assert step["result_sha256"] == sha256_obj(evidence_view.run_claim(CASE_PATH, claim_id))
    code, _, report = get("/case.html")
    assert code == 200
    assert report.count("Проверка документов (EV)") >= len(claims)
    for step in ev_steps:
        assert html.escape(step["hash"]) in report
    for _, codes in claims.values():
        for c in codes:
            assert c in report

    # journal: F4, F5 and one EV entry per claim page, with the contract request and the result hash
    entries = journal(state)
    functions = [e["function"] for e in entries]
    assert "F4" in functions
    assert "F5" in functions
    ev_entries = [e for e in entries if e["function"] == "EV"]
    assert {(e["params"]["claim_id"], e["result_sha256"]) for e in ev_entries} >= {
        (c, sha256_obj(evidence_view.run_claim(CASE_PATH, c))) for c in claims}
    assert all(e["params"]["case_path"] == CASE_PATH for e in ev_entries)
    shas = {e["result_sha256"] for e in entries}
    assert all(s["result_sha256"] in shas for s in bundle["steps"])


@pytest.mark.usefixtures("offline")
def test_offline_guard_blocks_other_hosts() -> None:
    """The guard is real: a connection to any other host fails before it leaves the machine."""
    with pytest.raises(AssertionError, match="network access"):
        socket.create_connection(("203.0.113.1", 80), timeout=1)
