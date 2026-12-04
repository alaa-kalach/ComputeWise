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
# What the model writes (v2): placeholders, never a number. Filled in, it is exactly GOOD_WARNING.
GOOD_RAW = ("{team_name} has spent {forecast.spent_usd} of its {forecast.balance_usd} budget and is projected to "
            "reach {forecast.projected_total_usd}, so its money will run out in about {forecast.days_until_runout} "
            "days. The biggest spender is {top_drivers[0].label}.")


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
def test_good_model_text_is_used_with_the_numbers_filled_in_by_code():
    w = LLMWriter(FakeLLM(GOOD_RAW))
    assert w("warn_user", WARN_FACTS) == GOOD_WARNING
    assert w.log[0]["source"] == "llm" and w.log[0]["tokens"] == 100 and w.log[0]["raw"] == GOOD_RAW


def test_the_model_gets_the_facts_the_placeholders_and_no_tools():
    llm = FakeLLM(GOOD_RAW)
    LLMWriter(llm)("warn_user", WARN_FACTS)
    prompt = llm.calls[0][1]["content"]
    assert "tools" not in llm.calls[0][0] and "Lina's RTX A5000 pod" in prompt
    assert "{forecast.spent_usd} = $41.00" in prompt and "Never write a digit" in llm.calls[0][0]["content"]


def test_a_number_written_by_the_model_falls_back_to_the_template():
    w = LLMWriter(FakeLLM(GOOD_WARNING))  # right numbers, but written by the model, not by code
    assert w("warn_user", WARN_FACTS) == templates.write("warn_user", WARN_FACTS)
    assert w.log[0]["source"] == "template" and w.log[0]["why"] == "placeholder_check"
    assert w.log[0]["raw"] == GOOD_WARNING  # kept for the text evaluation


def test_a_reason_gets_its_action_line_from_code():
    action = templates.write("propose_pod_stop", POD_FACTS).split("\n")[2]
    raw = ("ISSUE: {pod.user}'s {pod.gpu_type} pod in {team_name} is idle.\n"
           "EVIDENCE: Unused for {pod.idle_hours} hours, costing {pod.idle_cost_usd}.\n"
           "PROPOSED ACTION: {proposed_action}\nIF IGNORED: It keeps billing.")
    w = LLMWriter(FakeLLM(raw))
    text = w("propose_pod_stop", POD_FACTS)
    assert w.log[0]["source"] == "llm" and text.split("\n")[2] == action
    assert "Unused for 30 hours, costing $15.00." in text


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
    w = LLMWriter(FakeLLM(GOOD_RAW))
    w("warn_user", WARN_FACTS)
    w.llm.content = "no numbers right but no spender named"
    w("warn_user", WARN_FACTS)
    s = w.stats()
    assert (s["calls"], s["llm_used"], s["template_used"], s["llm_pass_rate"]) == (2, 1, 1, 0.5)
    assert s["fallback_reasons"] == {"format_check": 1} and s["tokens"] == 200


def test_the_model_is_given_the_jump_and_the_overspend_computed_by_code():
    facts = {"team_name": "FYP Team 1", "forecast": FORECAST, "key": {"label": "Omar's key"},
             "anomaly": {"kind": "spike", "latest_usd": 9.0, "baseline_usd": 1.0, "ratio": 9.0}}
    llm = FakeLLM("x")
    LLMWriter(llm)("propose_key_disable", facts)
    prompt = llm.calls[0][1]["content"]
    assert "{anomaly.jump_usd} = $8.00" in prompt and "{forecast.projected_over_budget_usd} = $15.00" in prompt
    assert "jump_usd" not in str(facts)  # the decision's own facts stay as they were


def test_an_idle_pod_reason_about_the_budget_only_falls_back_to_the_template():
    raw = ("ISSUE: The budget for {team_name} is projected to run out.\nEVIDENCE: It has spent {forecast.spent_usd}.\n"
           "PROPOSED ACTION: {proposed_action}\nIF IGNORED: The team runs out of money.")
    w = LLMWriter(FakeLLM(raw))
    assert w("propose_pod_stop", POD_FACTS) == templates.write("propose_pod_stop", POD_FACTS)
    assert w.log[0]["why"] == "format_check"
    assert "the reason does not say how long the pod has been idle" in w.log[0]["problems"]


def test_each_reason_is_told_what_it_is_about():
    llm = FakeLLM("x")
    LLMWriter(llm)("propose_pod_stop", POD_FACTS)
    assert "The ISSUE is the idle pod, not the budget" in llm.calls[0][1]["content"]


def test_a_department_reason_must_name_the_professor_and_what_jumped():
    facts = {"professor_name": "Prof. Haddad", "budget": {"grant_ceiling_usd": 300.0, "spent_usd": 38.0,
             "projected_demand_usd": 85.1, "will_exceed_ceiling": False},
             "jumps": [{"label": "rami's key key-w1", "team_name": "FYP W1", "latest_usd": 9.0, "baseline_usd": 1.0}]}
    template = templates.write("escalate_to_department", facts)
    assert check_text("escalate_to_department", facts, template) == []
    unnamed = "ISSUE: A spike on key-w1.\nEVIDENCE: It rose.\n" + template.split("\n")[2] + "\nIF IGNORED: More spend."
    problems = check_text("escalate_to_department", facts, unnamed)
    assert "the professor is not named: Prof. Haddad" in problems
    assert "the key or pod that jumped is not named: rami's key key-w1" in problems


def test_a_slow_climb_must_not_be_called_sudden():
    facts = {"team_name": "FYP Kudu", "forecast": FORECAST, "key": {"label": "maha's key key-2"},
             "anomaly": {"kind": "climb", "latest_usd": 3.1, "baseline_usd": 0.7, "ratio": 4.4, "rising_days": 5}}
    template = templates.write("propose_key_disable", facts)
    assert check_text("propose_key_disable", facts, template) == []  # the template says "more every day"
    sudden = template.replace("has spent more every day for 5 days", "suddenly spent much more")
    assert "a slow climb is called sudden" in check_text("propose_key_disable", facts, sudden)
