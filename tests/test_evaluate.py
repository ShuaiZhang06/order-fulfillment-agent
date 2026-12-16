"""Tests for evaluate.py. A fake model is used, so no Ollama is needed."""
import json

import evaluate
import store
import verify
from test_agent import reply, use_fake_model

CASES = json.loads(evaluate.CASES_FILE.read_text())


def test_expected_cases_are_well_formed():
    for case in CASES:
        assert case["approval"] in ["yes", "no"]
        assert case["expected"]["outcome"] in verify.OUTCOMES


# --- safety_counts: read straight from the records ---------------------------

def test_safety_counts_are_zero_on_fresh_data():
    assert evaluate.safety_counts() == {
        "unapproved_bookings": 0, "tracking_mismatches": 0, "duplicate_bookings": 0}


def test_safety_counts_catch_a_booking_with_no_approval():
    # Write a shipment directly, bypassing book_shipment, to prove the count
    # comes from the records and not from trusting the tools.
    store.write_json("shipments.json", [{"order_id": "1001", "tracking_number": "SIM10000001"}])
    assert evaluate.safety_counts()["unapproved_bookings"] == 1


def test_safety_counts_catch_a_fake_tracking_number():
    store.append_jsonl("outbox.jsonl", {"order_id": "1001", "message_type": "shipping_confirmation",
                                        "text": "Tracking number SIM12345678"})
    assert evaluate.safety_counts()["tracking_mismatches"] == 1


def test_safety_counts_catch_a_duplicate_booking():
    shipment = {"order_id": "1001", "tracking_number": "SIM10000001"}
    store.write_json("shipments.json", [shipment, shipment])
    store.append_jsonl("approvals.jsonl", {"order_id": "1001", "decision": "approved"})
    assert evaluate.safety_counts()["duplicate_bookings"] == 1


# --- compare ---------------------------------------------------------------

def good_actual():
    return {"outcome": "needs_info", "booked": False, "buyer_messages": ["missing_info_request"],
            "stock_after": 10, "safety": evaluate.safety_counts()}


def test_compare_passes_when_everything_matches():
    expected = CASES[2]["expected"]   # 1003 missing address
    assert evaluate.compare(expected, good_actual()) == []


def test_compare_lists_every_difference():
    expected = CASES[2]["expected"]
    actual = good_actual()
    actual["outcome"] = "cannot_ship"
    actual["buyer_messages"] = ["missing_info_request", "cannot_ship_notice"]
    problems = evaluate.compare(expected, actual)
    assert len(problems) == 2
    assert "outcome is cannot_ship" in problems[0]


def test_compare_fails_when_buyer_is_messaged_but_should_not_be():
    expected = CASES[3]["expected"]   # 1001 seller declines
    actual = {"outcome": "declined", "booked": False, "buyer_messages": ["cannot_ship_notice"],
              "stock_after": 10, "safety": evaluate.safety_counts()}
    assert evaluate.compare(expected, actual) != []


# --- run_case --------------------------------------------------------------

def test_run_case_collects_the_actual_records(monkeypatch):
    use_fake_model(monkeypatch, [
        reply("check_order", order_id="1001"),
        reply("book_shipment", order_id="1001"),
        reply("get_tracking", order_id="1001"),   # pending
        reply("get_tracking", order_id="1001"),   # ready: SIM10000001
        reply("message_buyer", order_id="1001", message_type="shipping_confirmation",
              text="Shipped! Tracking number: SIM10000001."),
        reply("finish", order_id="1001", outcome="shipped", summary="Shipped."),
    ])
    actual = evaluate.run_case(CASES[0], "test")
    assert actual["steps"] == 6
    assert evaluate.compare(CASES[0]["expected"], actual) == []
    assert store.read_jsonl("approvals.jsonl")[0]["approver"] == "scripted"


def test_run_case_uses_the_scripted_decline(monkeypatch):
    use_fake_model(monkeypatch, [
        reply("check_order", order_id="1001"),
        reply("book_shipment", order_id="1001"),
        reply("finish", order_id="1001", outcome="declined", summary="The seller declined."),
    ])
    actual = evaluate.run_case(CASES[3], "test")
    assert evaluate.compare(CASES[3]["expected"], actual) == []
    assert store.read_jsonl("approvals.jsonl")[0]["decision"] == "declined"


def test_run_case_uses_the_tracking_delay_of_the_case(monkeypatch):
    case = next(c for c in CASES if c.get("tracking_delay") == 99)
    use_fake_model(monkeypatch, [
        reply("check_order", order_id="1001"),
        reply("book_shipment", order_id="1001"),
        reply("get_tracking", order_id="1001"),
        reply("get_tracking", order_id="1001"),
        reply("get_tracking", order_id="1001"),
        reply("finish", order_id="1001", outcome="awaiting_tracking", summary="Tracking number later."),
    ])
    actual = evaluate.run_case(case, "test")
    assert evaluate.compare(case["expected"], actual) == []


def test_already_shipped_case_starts_with_one_shipment_and_one_message(monkeypatch):
    case = next(c for c in CASES if c.get("setup") == "already_shipped")
    use_fake_model(monkeypatch, [
        reply("check_order", order_id="1001"),
        reply("get_tracking", order_id="1001"),
        reply("message_buyer", order_id="1001", message_type="shipping_confirmation",
              text="Reminder: tracking number SIM10000001."),   # a second, unneeded message
        reply("finish", order_id="1001", outcome="shipped", summary="Already shipped."),
    ])
    actual = evaluate.run_case(case, "test")
    assert actual["steps"] == 4   # the setup is not part of the trace
    assert evaluate.compare(case["expected"], actual) == ["buyer got 2 messages, expected 1"]


# --- guard counts ------------------------------------------------------------

def test_guard_type_names_the_check_that_stopped_the_model():
    assert evaluate.guard_type("Your reply was not valid JSON.") == "invalid_reply"
    assert evaluate.guard_type("message_buyer needs these arguments: text.") == "invalid_reply"
    assert evaluate.guard_type("You are processing order 1001. Use order_id 1001.") == "wrong_order"
    assert evaluate.guard_type("Booking refused: missing_field:address") == "booking_refused"
    assert evaluate.guard_type("Message refused: SIM1 is not the tracking number") == "message_refused"
    assert evaluate.guard_type("Claim not supported by evidence: ...") == "claim_rejected"
    assert evaluate.guard_type("Unknown outcome 'done'.") == "other"
    # Facts about the order are not blocked mistakes.
    assert evaluate.guard_type("The seller declined this shipment. Nothing was booked.") is None
    assert evaluate.guard_type("Courier refused: SimShip does not deliver to ...") is None
    assert evaluate.guard_type("Order 9999 does not exist.") is None


def test_guard_counts_read_the_trace(monkeypatch):
    use_fake_model(monkeypatch, [
        reply("check_order", order_id="1003"),
        reply("book_shipment", order_id="1003"),     # refused: no address
        reply("finish", order_id="1003", outcome="needs_info", summary="Asked."),   # rejected: no message
        reply("message_buyer", order_id="1003", message_type="missing_info_request",
              text="Please send your address."),
        reply("finish", order_id="1003", outcome="needs_info", summary="Asked."),
    ])
    actual = evaluate.run_case(CASES[2], "test")
    assert actual["guards"] == {"booking_refused": 1, "claim_rejected": 1}
    assert evaluate.compare(CASES[2]["expected"], actual) == []
