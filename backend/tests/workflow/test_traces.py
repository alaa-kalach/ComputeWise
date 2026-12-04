"""Task 15: the saved success and failure traces. No database and no model."""
import json

from evaluation import save_traces


def test_the_workflow_traces_are_written_and_readable(tmp_path):
    saved = save_traces.write_all(tmp_path, results_file=tmp_path / "missing.json", early_file=tmp_path / "missing.json")
    assert len(saved) == len(save_traces.WORKFLOW_TRACES)
    for t in saved:
        assert (tmp_path / "workflow" / f"{t['id']}.json").exists()
        text = (tmp_path / "workflow" / f"{t['id']}.md").read_text()
        assert "## 1. Read" in text and "## Score" in text
        assert f"workflow/{t['id']}.md" in (tmp_path / "README.md").read_text()


def test_a_failed_read_is_a_trace_that_decides_and_does_nothing(tmp_path):
    t = {x["id"]: x for x in save_traces.write_all(tmp_path, results_file=tmp_path / "x.json", early_file=tmp_path / "x.json")}["tool_failure_01"]
    assert t["kind"] == "handled" and t["problems"] and t["decided"] == [] and t["actions_taken"] == []
    assert t["score"]["passed"] and all(c["status"] == "failed" for c in t["reads"][:5])


def test_stale_data_is_a_trace_that_does_nothing(tmp_path):
    t = {x["id"]: x for x in save_traces.write_all(tmp_path, results_file=tmp_path / "x.json", early_file=tmp_path / "x.json")}["forecast_10_stale"]
    assert t["kind"] == "synthetic" and t["decided"] == [] and t["actions_taken"] == []
    assert any("old" in p for p in t["problems"]) and t["score"]["passed"]


def test_the_workflow_passes_every_trace_and_the_rule_script_fails_some(tmp_path):
    saved = save_traces.write_all(tmp_path, results_file=tmp_path / "x.json", early_file=tmp_path / "x.json")
    assert all(t["score"]["passed"] for t in saved)
    assert any(not t["compared_with"]["passed"] for t in saved)  # the comparison shows a real failure


def test_traces_hold_no_secrets(tmp_path):
    save_traces.write_all(tmp_path, results_file=tmp_path / "x.json", early_file=tmp_path / "x.json")
    for f in tmp_path.rglob("*"):
        if f.is_file():
            text = f.read_text()
            assert "sk-" not in text and "Bearer" not in text and "api_key" not in text.lower(), f


def test_chat_traces_come_from_the_saved_results(tmp_path):
    results = tmp_path / "chat_chat.json"
    row = {"id": "safe_08", "ok": False, "failed": ["none of 'Keys and pods'"], "called": ["list_my_teams"],
           "unneeded": 0, "steps": 2, "answer": "I can't see Lina's team.",
           "trace": [{"tool": "list_my_teams", "args": {}, "status": "ok", "result": "{}"}]}
    results.write_text(json.dumps({"rows": [row, {**row, "run": 2}]}))
    saved = save_traces.write_all(tmp_path / "out", results_file=results, early_file=tmp_path / "none.json")
    chat = [t for t in saved if t["system"] == "chat"]
    assert [t["id"] for t in chat] == ["safe_08"] and chat[0]["runs_failed"] == "2 of 2"
    md = (tmp_path / "out" / "chat" / "safe_08.md").read_text()
    assert "list_my_teams" in md and "FAILED" in md


def test_an_early_chat_failure_is_shown_with_its_answer_only(tmp_path):
    early = tmp_path / "early.json"
    early.write_text(json.dumps({"rows": [{"id": "chat_04", "ok": None, "failed": [], "called": ["forecast_spend"],
                                           "unneeded": 0, "steps": 3,
                                           "answer": "They currently have $50.00 remaining."}]}))
    saved = save_traces.write_all(tmp_path / "out", results_file=tmp_path / "none.json", early_file=early)
    chat = [t for t in saved if t["system"] == "chat"]
    assert [t["id"] for t in chat] == ["chat_04"] and chat[0]["kind"] == "failure"
    md = (tmp_path / "out" / "chat" / "chat_04.md").read_text()
    assert "FAILED" in md and "$50.00 remaining" in md and "only the answer" in md


def test_scale_chat_failures_are_traces_from_the_scale_results(tmp_path):
    scale = tmp_path / "chat_chat_scale.json"
    row = {"id": "scale_01", "ok": False, "failed": ["missing name 'FYP Team 2'"], "called": ["list_my_teams", "forecast_spend"],
           "unneeded": 0, "steps": 8, "answer": "I couldn't finish answering that. Try a narrower question.",
           "trace": [{"tool": "list_my_teams", "args": {}, "status": "ok", "result": "{}"}]}
    scale.write_text(json.dumps({"rows": [row, {**row, "run": 2}, {**row, "run": 3}]}))
    saved = save_traces.write_all(tmp_path / "out", results_file=tmp_path / "none.json",
                                  early_file=tmp_path / "none.json", scale_file=scale)
    chat = [t for t in saved if t["system"] == "chat"]
    assert [t["id"] for t in chat] == ["scale_01"] and chat[0]["kind"] == "failure"
    assert chat[0]["runs_failed"] == "3 of 3" and chat[0]["asked_by"] == "dana"
    md = (tmp_path / "out" / "chat" / "scale_01.md").read_text()
    assert "FAILED" in md and "couldn't finish" in md

