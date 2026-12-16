"""Tests for chat mode in run.py. A fake model is used, so no Ollama is needed."""
import run
import store
from test_agent import reply, use_fake_model
from test_understand import ids, said


def type_lines(monkeypatch, lines):
    lines = list(lines)
    monkeypatch.setattr("builtins.input", lambda prompt: lines.pop(0))


def test_chat_runs_the_agent_on_the_order_the_model_picks(monkeypatch):
    type_lines(monkeypatch, ["check order 9999", "quit"])
    use_fake_model(monkeypatch, [
        said("process", ids("9999")),                                # understanding step
        reply("check_order", order_id="9999"),                       # agent loop
        reply("finish", order_id="9999", outcome="not_found", summary="No such order."),
    ])
    run.chat("test")
    trace = store.read_jsonl("trace.jsonl")
    assert [step["order_id"] for step in trace] == ["9999", "9999"]
    assert trace[-1]["result"]["ok"] is True


def test_no_action_starts_nothing(monkeypatch, capsys):
    type_lines(monkeypatch, ["don't ship 1001 yet", "quit"])
    use_fake_model(monkeypatch, [said("no_action", [], "OK, I will not process order 1001.")])
    run.chat("test")
    assert store.read_jsonl("trace.jsonl") == []
    assert "I will not process order 1001" in capsys.readouterr().out


def test_clarifying_question_then_answer(monkeypatch):
    type_lines(monkeypatch, ["process the order", "Carol's", "quit"])
    use_fake_model(monkeypatch, [
        said("ask_seller", [], "Which order do you mean?"),
        said("process", [{"buyer": "Carol"}]),
        reply("check_order", order_id="1003"),
        reply("message_buyer", order_id="1003", message_type="missing_info_request",
              text="Please send us your shipping address."),
        reply("finish", order_id="1003", outcome="needs_info", summary="Asked for the address."),
    ])
    run.chat("test")
    assert store.read_jsonl("trace.jsonl")[-1]["result"]["ok"] is True


def test_too_many_questions_start_over(monkeypatch, capsys):
    type_lines(monkeypatch, ["ship it", "that one", "the other one", "quit"])
    use_fake_model(monkeypatch, [said("ask_seller", [], "Which order?")] * run.MAX_QUESTIONS)
    run.chat("test")
    assert "start over" in capsys.readouterr().out


def test_regex_parser_needs_no_model_to_understand(monkeypatch, capsys):
    type_lines(monkeypatch, ["check 1001 and 1003", "quit"])
    use_fake_model(monkeypatch, [])   # any model call would fail
    run.chat("test", parser="regex")
    assert "Please name one order number" in capsys.readouterr().out


def test_chat_stops_when_input_ends(monkeypatch):
    def input_closed(prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", input_closed)
    run.chat("test")   # returns instead of crashing
