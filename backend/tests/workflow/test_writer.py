"""The LLM writer and its checks, with a fake model. No database, no real model."""
from app.agent.gates import reason_missing
from app.workflow import templates
from app.workflow.writer import LLMWriter, check_text

FORECAST = {"balance_usd": 50.0, "spent_usd": 41.0, "projected_total_usd": 65.0, "days_until_runout": 4.0}
WARN_FACTS = {"team_name": "FYP Team 2", "forecast": FORECAST, "window_days": 7,
              "top_drivers": [{"label": "Lina's RTX A5000 pod", "last_7_days_usd": 41.0, "spent_usd": 41.0}]}
POD_ID = "6f1c3a9e-2b7d-4e8a-9c21-7d4e5f6a8b90"
POD_FACTS = {"team_name": "FYP Team 1", "forecast": FORECAST, "pod": {
    "id": POD_ID, "user": "Omar", "gpu_type": "RTX A4000", "hourly_usd": 0.5, "idle_hours": 30.0, "idle_cost_usd": 15.0}}

GOOD_WARNING = ("FYP Team 2 has spent $41.00 of its $50.00 budget and is projected to reach $65.00, so its money "
                "will run out in about 4 days. The biggest spender is Lina's RTX A5000 pod.")


class FakeLLM:
    def __init__(self, content=None, error=None):
        self.content, self.error, self.calls = content, error, []

    def chat(self, messages, tools=None, cache_tag=""):
        self.calls.append(messages)
        if self.error:
            raise self.error
        return {"content": self.content, "tool_calls": [], "usage": {"total_tokens": 100}}


def pod_reason(action=None):
    template = templates.write("propose_pod_stop", POD_FACTS)
    lines = template.split("\n")
    if action:
        lines[2] = action
    return "\n".join(lines)


# ---------------------------------------------------------------- the checks
def test_a_text_with_only_the_facts_passes():
    assert check_text("warn_user", WARN_FACTS, GOOD_WARNING) == []


def test_money_written_in_other_ways_still_passes():
    assert check_text("warn_user", WARN_FACTS, "Lina's RTX A5000 pod: $41 of $50, forecast $65.") == []
    assert check_text("warn_user", WARN_FACTS, "Lina's RTX A5000 pod. $1,000 is wrong.") != []


def test_an_invented_number_is_caught():
    problems = check_text("warn_user", WARN_FACTS, GOOD_WARNING.replace("$65.00", "$70.00"))
    assert problems == ["number not in the facts: 70.00"]


def test_a_number_the_model_worked_out_itself_is_caught():
    assert check_text("warn_user", WARN_FACTS, GOOD_WARNING + " That is $24.00 over.") != []


def test_an_invented_id_is_caught():
    text = pod_reason().replace("Stop this pod.", "Stop pod 11111111-2222-3333-4444-555555555555.")
    assert any(p.startswith("id not in the facts") for p in check_text("propose_pod_stop", POD_FACTS, text))


def test_a_known_id_is_fine_and_its_digits_are_not_read_as_numbers():
    text = pod_reason() + f" Pod {POD_ID}."
    assert check_text("propose_pod_stop", POD_FACTS, text) == []


def test_the_warning_must_name_the_top_spender():
    assert check_text("warn_user", WARN_FACTS, "Your team will run out of money in about 4 days.") != []


def test_a_reason_needs_four_lines_and_cannot_change_the_action():
    expected = pod_reason().split("\n")[2]
    assert check_text("propose_pod_stop", POD_FACTS, pod_reason(), expected) == []
    assert check_text("propose_pod_stop", POD_FACTS, "ISSUE: x\nEVIDENCE: y", expected) != []
    changed = pod_reason("PROPOSED ACTION: Terminate this pod for good.")
    assert check_text("propose_pod_stop", POD_FACTS, changed, expected) == ["the PROPOSED ACTION line was changed"]


# ---------------------------------------------------------------- the writer
def test_good_model_text_is_used():
    w = LLMWriter(FakeLLM(GOOD_WARNING))
    assert w("warn_user", WARN_FACTS) == GOOD_WARNING
    assert w.log[0]["source"] == "llm" and w.log[0]["tokens"] == 100


def test_the_model_gets_the_facts_and_no_tools():
    llm = FakeLLM(GOOD_WARNING)
    LLMWriter(llm)("warn_user", WARN_FACTS)
    assert "tools" not in llm.calls[0][0] and "Lina's RTX A5000 pod" in llm.calls[0][1]["content"]


def test_bad_text_falls_back_to_the_template():
    w = LLMWriter(FakeLLM(GOOD_WARNING.replace("$65.00", "$70.00")))
    assert w("warn_user", WARN_FACTS) == templates.write("warn_user", WARN_FACTS)
    assert w.log[0]["source"] == "template" and w.log[0]["why"] == "number_check"


def test_a_missing_line_falls_back_with_a_format_reason():
    w = LLMWriter(FakeLLM("ISSUE: the pod is idle."))
    assert w("propose_pod_stop", POD_FACTS) == templates.write("propose_pod_stop", POD_FACTS)
    assert w.log[0]["why"] == "format_check"


def test_a_model_that_is_down_never_stops_the_review():
    w = LLMWriter(FakeLLM(error=ConnectionError("down")))
    assert w("warn_user", WARN_FACTS) == templates.write("warn_user", WARN_FACTS)
    assert w.log[0]["why"] == "llm_error: ConnectionError"


def test_an_empty_answer_falls_back():
    w = LLMWriter(FakeLLM(None))
    assert w("warn_user", WARN_FACTS) == templates.write("warn_user", WARN_FACTS)


def test_the_template_text_itself_always_passes_its_own_checks():
    for kind, facts in (("warn_user", WARN_FACTS), ("propose_pod_stop", POD_FACTS)):
        assert check_text(kind, facts, templates.write(kind, facts), None) == []
    assert not reason_missing(templates.write("propose_pod_stop", POD_FACTS))


def test_the_stats_count_what_task_16_needs():
    w = LLMWriter(FakeLLM(GOOD_WARNING))
    w("warn_user", WARN_FACTS)
    w.llm.content = "no numbers right but no spender named"
    w("warn_user", WARN_FACTS)
    s = w.stats()
    assert (s["calls"], s["llm_used"], s["template_used"], s["llm_pass_rate"]) == (2, 1, 1, 0.5)
    assert s["fallback_reasons"] == {"format_check": 1} and s["tokens"] == 200
