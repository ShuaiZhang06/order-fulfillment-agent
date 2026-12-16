"""Tests for evaluate_requests.py: the metrics must count the right things."""
import json

import evaluate_requests
import understand

SENTENCES = json.loads(evaluate_requests.REQUESTS_FILE.read_text())


HOLDOUT = json.loads((evaluate_requests.ROOT / "tests" / "requests_holdout.json").read_text())


def test_request_sets_are_well_formed():
    assert len(SENTENCES) == 40
    assert len(HOLDOUT) == 14
    for s in SENTENCES + HOLDOUT:
        assert s["expected"]["intent"] in understand.INTENTS
        assert (s["expected"]["intent"] == "process") == bool(s["expected"]["order_ids"])
    # The holdout sentences are new, not copies of the main set.
    assert not {s["text"] for s in HOLDOUT} & {s["text"] for s in SENTENCES}


def got(intent, order_ids=()):
    return understand.answer(intent, list(order_ids), "")


def test_exact_answer():
    expected = {"intent": "process", "order_ids": ["1001", "1003"]}
    s = evaluate_requests.score(expected, got("process", ["1003", "1001"]))   # order does not matter
    assert s == {"exact": True, "wrong_start": False, "missed_start": False, "needless_ask": False}


def test_starting_an_order_the_seller_said_not_to_is_a_wrong_start():
    expected = {"intent": "no_action", "order_ids": []}
    s = evaluate_requests.score(expected, got("process", ["1001"]))
    assert s["wrong_start"] and not s["missed_start"] and not s["exact"]


def test_asking_when_the_answer_was_clear_is_a_missed_start_and_a_needless_ask():
    expected = {"intent": "process", "order_ids": ["1001"]}
    s = evaluate_requests.score(expected, got("ask_seller"))
    assert s["missed_start"] and s["needless_ask"] and not s["wrong_start"]


def test_one_wrong_and_one_missing_order():
    expected = {"intent": "process", "order_ids": ["1001", "1003"]}
    s = evaluate_requests.score(expected, got("process", ["1001", "1004"]))
    assert s["wrong_start"] and s["missed_start"]


def test_no_action_instead_of_ask_starts_nothing_but_is_not_exact():
    expected = {"intent": "ask_seller", "order_ids": []}
    s = evaluate_requests.score(expected, got("no_action"))
    assert not s["exact"] and not s["wrong_start"] and not s["missed_start"]
