"""Tests for understand.py. A fake model is used, so no Ollama is needed."""
import json

import pytest

import understand
from test_agent import use_fake_model


def said(intent, refs=(), reply=""):
    """Build a model answer in the format the understanding prompt asks for."""
    return json.dumps({"reason": "test", "intent": intent, "refs": list(refs), "reply": reply})


def ids(*order_ids):
    """Refs for orders the seller named by number."""
    return [{"order_id": order_id} for order_id in order_ids]


# --- regex_understand: the mini project's behaviour ----------------------------

@pytest.mark.parametrize("text, intent, order_ids", [
    ("check order 1001", "process", ["1001"]),
    ("what about 1003?", "process", ["1003"]),
    ("Process order #1002 please", "process", ["1002"]),
    ("hello", "ask_seller", []),
    ("check 1001 and 1003", "ask_seller", []),   # more than one number: ask for one
    ("don't ship 1001", "process", ["1001"]),     # the weakness the model is meant to fix
])
def test_regex_understand(text, intent, order_ids):
    got = understand.regex_understand(text)
    assert (got["intent"], got["order_ids"]) == (intent, order_ids)


# --- check_answer: Python finds the orders ---------------------------------------

def check(raw, seller_words):
    got, error = understand.check_answer(raw, seller_words)
    assert error is None, error
    return got["intent"], got["order_ids"]


def test_order_numbers_the_seller_said():
    assert check(said("process", ids("1001", "#1003")), "do 1001 and #1003") == ("process", ["1001", "1003"])


def test_order_number_the_seller_did_not_say_is_refused():
    got, error = understand.check_answer(said("process", ids("1007")), "ship Alice's mug")
    assert got is None
    assert error.startswith("Invented order id 1007")


def test_unknown_order_the_seller_named_is_passed_on():
    # Whether it exists is the agent loop's job: it will finish with not_found.
    assert check(said("process", ids("9999")), "check order 9999") == ("process", ["9999"])


def test_buyer_name_is_looked_up():
    assert check(said("process", [{"buyer": "alice"}]), "ship Alice's mug") == ("process", ["1001"])
    assert check(said("process", [{"buyer": "Bob Li"}]), "process Bob Li's order") == ("process", ["1002"])


def test_quantity_is_looked_up():
    assert check(said("process", [{"quantity": 12}]), "the order with 12 mugs") == ("process", ["1002"])


def test_quantity_that_matches_two_orders_asks_the_seller():
    got, error = understand.check_answer(said("process", [{"quantity": "1"}]), "process the order with 1 mug")
    assert got["intent"] == "ask_seller"
    assert got["order_ids"] == []
    assert got["reply"] == "Which order do you mean: 1003 (Carol Wang) or 1004 (Dan Park)?"


def test_name_that_matches_no_order_asks_the_seller():
    got, error = understand.check_answer(said("process", [{"buyer": "Eve"}]), "ship Eve's order")
    assert got["intent"] == "ask_seller"
    assert "could not find an order for Eve" in got["reply"]


def test_all_new_orders():
    assert check(said("process", [{"all_new": True}]), "process everything new") == \
        ("process", ["1001", "1002", "1003", "1004"])


def test_same_order_from_two_refs_is_kept_once():
    refs = ids("1001") + [{"buyer": "Alice"}]
    assert check(said("process", refs), "ship 1001, Alice's order") == ("process", ["1001"])


@pytest.mark.parametrize("ref, seller_words", [
    ({"quantity": 12}, "process the order with 1 mug"),    # copied from an old prompt example
    ({"buyer": "Alice"}, "ship the big order"),
    ({"all_new": True}, "ship it"),
])
def test_refs_the_seller_did_not_say_are_refused(ref, seller_words):
    got, error = understand.check_answer(said("process", [ref]), seller_words)
    assert got is None
    assert error.startswith("Invented ref")


def test_order_numbers_decide_when_the_seller_also_describes_the_order():
    refs = ids("1004") + [{"quantity": 1}, {"buyer": "Puffin Island"}]
    raw = said("process", refs)
    assert check(raw, "process order 1004, it's 1 mug going to Puffin Island") == ("process", ["1004"])


def test_process_without_refs_asks_the_seller():
    got, error = understand.check_answer(said("process", []), "ship it")
    assert got["intent"] == "ask_seller"
    assert got["reply"] == understand.DEFAULT_REPLY["ask_seller"]


def test_empty_reply_gets_a_default_instead_of_another_try():
    got, error = understand.check_answer(said("no_action", [], ""), "don't ship 1001")
    assert got["reply"] == understand.DEFAULT_REPLY["no_action"]


def test_refs_are_kept_in_the_answer():
    got, error = understand.check_answer(said("process", [{"buyer": "Alice"}]), "ship Alice's mug")
    assert got["refs"] == [{"buyer": "Alice"}]


def test_no_action_never_starts_an_order():
    raw = said("no_action", ids("1001"), "OK, I will hold 1001.")
    assert check(raw, "don't ship 1001") == ("no_action", [])


@pytest.mark.parametrize("raw, expected_error", [
    ("not json", "not valid JSON"),
    ('["a list"]', "must be a JSON object"),
    (said("refund", ids("1001")), "Unknown intent"),
    (json.dumps({"intent": "process", "refs": "1001"}), "refs must be a list"),
    (said("process", [{"city": "Springfield"}]), "Unknown ref"),
])
def test_bad_answers_are_explained_to_the_model(raw, expected_error):
    got, error = understand.check_answer(raw, "check order 1001")
    assert got is None
    assert expected_error in error


# --- model_understand -----------------------------------------------------------

def test_model_gets_a_second_try_after_a_bad_answer(monkeypatch):
    use_fake_model(monkeypatch, [said("process", ids("1007")), said("process", [{"buyer": "Alice"}])])
    got = understand.model_understand("ship Alice's mug")
    assert got["order_ids"] == ["1001"]
    assert len(got["rejected"]) == 1


def test_two_bad_answers_process_nothing(monkeypatch):
    use_fake_model(monkeypatch, ["not json", said("process", ids("1007"))])
    got = understand.model_understand("ship Alice's mug")
    assert got["intent"] == "ask_seller"
    assert got["order_ids"] == []
    assert got["reply"] == understand.GIVE_UP


def test_clarification_passes_the_earlier_question_to_the_model(monkeypatch):
    seen = []

    def fake_model(messages):
        seen.append(messages)
        return said("process", ids("1004"))

    monkeypatch.setattr("agent.ask_model", fake_model)
    history = [("process the order with 1 mug", "Which order do you mean: 1003 (Carol Wang) or 1004 (Dan Park)?")]
    got = understand.model_understand("1004", history)
    assert got["order_ids"] == ["1004"]
    contents = [m["content"] for m in seen[0]]
    assert "Seller: process the order with 1 mug" in contents
    assert contents[-1] == "Seller: 1004"


def test_model_never_sees_the_order_table(monkeypatch):
    seen = []

    def fake_model(messages):
        seen.append(messages)
        return said("process", [{"buyer": "Dan"}])

    monkeypatch.setattr("agent.ask_model", fake_model)
    assert understand.model_understand("what about Dan's order?")["order_ids"] == ["1004"]
    everything = json.dumps(seen[0])
    assert "Dan Park" not in everything and "Puffin" not in everything
