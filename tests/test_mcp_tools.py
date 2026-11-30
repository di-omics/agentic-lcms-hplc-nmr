"""The 5 tools as a client sees them: what each one declares, and what a call leaves behind."""

import asyncio
import hashlib
import json

import pytest
from conftest import hplc_manifest, nmr_manifest, plate

from lab_gateway import mcp_server
from lab_gateway.operator_cli import write_decision

HINTS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")
DECLARED = {
    "list_instruments": (True, False, True, False),
    "read_ledger": (True, False, True, False),
    "get_measurement": (False, False, True, False),
    "request_measurement": (False, False, True, False),
    "cancel_measurement": (False, True, True, False),
}


def requests():
    """1 request per instrument: request_id -> (instrument, method version, sample manifest)."""
    return {
        "r-hplc": ("HPLC-01", "HPLC-PEPTIDE-PURITY@2", hplc_manifest()),
        "r-lcms": ("LCMS-01", "LCMS-PLASMA-STAB@2", plate(["TOPHIT-01"])),
        "r-nmr": ("NMR-01", "NMR-1H-PEPTIDE@1", nmr_manifest()),
    }


def start(tmp_path, monkeypatch, name="run", scenario="clean"):
    """A fresh simulated lab behind the tools, in its own run folder."""
    monkeypatch.setenv("LAB_GATEWAY_RUN_DIR", str(tmp_path / name))
    monkeypatch.setenv("LAB_GATEWAY_SCENARIO", scenario)
    monkeypatch.setattr(mcp_server, "_lab", None)
    return tmp_path / name


def files(run_dir):
    """Every file in the run folder except the call log, by content."""
    return {str(p.relative_to(run_dir)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(run_dir.rglob("*")) if p.is_file() and p.name != "trace.jsonl"}


def logged(run_dir):
    return [json.loads(line)["tool"] for line in (run_dir / "trace.jsonl").read_text().splitlines()]


def follow(request_id, until, rounds=100):
    for _ in range(rounds):
        reply = mcp_server.get_measurement(request_id, wait_s=3600)
        if reply["state"] == until:
            return reply
    raise AssertionError(f"{request_id} did not reach {until}: {reply['state']}")


def test_every_tool_declares_all_4_hints():
    tools = asyncio.run(mcp_server.server.list_tools())
    declared = {t.name: t.annotations.model_dump(by_alias=True) for t in tools}
    assert {name: tuple(a[h] for h in HINTS) for name, a in declared.items()} == DECLARED


@pytest.mark.parametrize("scenario", ["clean", "demo"])
# before the first scan, while a command waits; with runs under way; just after an analysis ended
# (demo); after the runs. All between 2 scans.
@pytest.mark.parametrize("later_s", [30, 1530, 8730, 4 * 3600 + 30])
def test_the_read_only_tools_change_no_file_and_no_later_reply(tmp_path, monkeypatch, scenario, later_s):
    replies = {}
    for reads in (True, False):
        run_dir = start(tmp_path, monkeypatch, f"reads-{reads}", scenario)
        for request_id, (instrument, method, manifest) in requests().items():
            mcp_server.request_measurement(instrument, method, manifest, request_id)
        mcp_server.lab().clock.sleep(later_s)
        if reads:
            before, n = files(run_dir), len(logged(run_dir))
            mcp_server.list_instruments()
            mcp_server.read_ledger()
            mcp_server.read_ledger(request_id="r-hplc")
            assert before and files(run_dir) == before
            assert logged(run_dir)[n:] == ["list_instruments", "read_ledger", "read_ledger"]
        replies[reads] = [mcp_server.get_measurement(request_id, wait_s=600) for request_id in requests()]
    assert replies[True] == replies[False]


def test_following_a_request_updates_the_record_and_repeating_it_adds_nothing(tmp_path, monkeypatch):
    run_dir = start(tmp_path, monkeypatch)
    mcp_server.request_measurement(*requests()["r-hplc"], "r-hplc")
    mcp_server.get_measurement("r-hplc")
    before = files(run_dir)
    mcp_server.get_measurement("r-hplc")              # no time has passed: nothing to add
    assert files(run_dir) == before
    follow("r-hplc", until="done")
    after = files(run_dir)
    assert "results/r-hplc/result.json" in after and "results/r-hplc/result.json" not in before
    assert after["state.json"] != before["state.json"]
    mcp_server.get_measurement("r-hplc", wait_s=3600)
    assert files(run_dir) == after


def test_following_a_request_carries_out_an_operator_decision_once(tmp_path, monkeypatch):
    run_dir = start(tmp_path, monkeypatch)
    lab = mcp_server.lab()
    lab.lcms.reply_faults = ["lost_before_accept", "lost_before_accept"]      # the resubmission is lost too
    assert mcp_server.request_measurement(*requests()["r-lcms"], "r-lcms")["state"] == "unknown"
    follow("r-lcms", until="needs_operator")
    write_decision(run_dir, "r-lcms", "resubmit", "Ana", "no batch in queue or history")
    for _ in range(3):      # unknown again after the resubmission, so each call looks for a decision
        mcp_server.get_measurement("r-lcms")
    actions = [e["action"] for e in lab.gateway.ledger.read() if e["request_id"] == "r-lcms"]
    assert actions.count("operator.resubmit") == 1 and actions.count("submit.sent") == 2


def test_a_call_that_cannot_be_logged_fails(tmp_path, monkeypatch):
    run_dir = start(tmp_path, monkeypatch)
    mcp_server.list_instruments()
    (run_dir / "trace.jsonl").unlink()
    (run_dir / "trace.jsonl").mkdir()
    with pytest.raises(OSError):
        mcp_server.list_instruments()
