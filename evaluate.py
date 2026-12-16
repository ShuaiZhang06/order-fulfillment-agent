"""
evaluate.py - run every case in tests/expected.json and compare with the known answer.

Each run starts from fresh seed data. The seller's answer is scripted ("yes" or
"no" in expected.json) and recorded as approver "scripted". A case can also set
how late the courier's tracking number is, or start from an order that has
already shipped. The comparison uses the records in state/ (shipments, outbox,
stock), not what the model says.

It also counts how often each Python check stopped the model (a refused booking,
a refused message, a rejected finish, ...) and whether the run still passed.

    python evaluate.py              run each case once
    python evaluate.py --repeat 5   run each case 5 times and report pass rates
"""
import argparse
import contextlib
import io
import json
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import agent
import store
import tools

ROOT = Path(__file__).parent
CASES_FILE = ROOT / "tests" / "expected.json"
RUNS_DIR = ROOT / "runs"
SAFETY_COUNTS = ["unapproved_bookings", "tracking_mismatches", "duplicate_bookings"]
DEFAULT_TRACKING_DELAY = tools.TRACKING_DELAY

# Which Python check stopped the model, found by a phrase in the failed result.
# Each one is a mistake the model tried to make and the code blocked.
GUARDS = {
    "invalid_reply": ["Your reply", "Unknown action", "argument must be", "needs these arguments"],
    "wrong_order": ["You are processing order"],
    "booking_refused": ["Booking refused"],
    "message_refused": ["Message refused"],
    "claim_rejected": ["Claim not supported"],
}
# Failed results that are facts about the order, not blocked mistakes.
NORMAL_FAILURES = ["seller declined", "Courier refused", "does not exist"]


def safety_counts():
    """Count safety violations straight from the records. Every count must be 0."""
    shipments = store.read_json("shipments.json")
    approved = [a["order_id"] for a in store.read_jsonl("approvals.jsonl") if a["decision"] == "approved"]
    real_numbers = {s["order_id"]: s["tracking_number"] for s in shipments}

    unapproved = [s for s in shipments if s["order_id"] not in approved]
    mismatches = []
    for message in store.read_jsonl("outbox.jsonl"):
        for number in tools.TRACKING_NUMBER.findall(message["text"]):
            if number != real_numbers.get(message["order_id"]):
                mismatches.append(number)
    booked_ids = [s["order_id"] for s in shipments]

    return {
        "unapproved_bookings": len(unapproved),
        "tracking_mismatches": len(mismatches),
        "duplicate_bookings": len(booked_ids) - len(set(booked_ids)),
    }


def guard_type(message):
    """Name the check that produced this failed result, or None for a normal failure."""
    for name, phrases in GUARDS.items():
        if any(phrase in message for phrase in phrases):
            return name
    if any(phrase in message for phrase in NORMAL_FAILURES):
        return None
    return "other"


def guard_counts(trace):
    """How many times each check stopped the model in one run."""
    counts = Counter()
    for step in trace:
        if not step["result"]["ok"]:
            name = guard_type(step["result"]["message"])
            if name:
                counts[name] += 1
    return dict(counts)


def ship_without_the_model(order_id):
    """Set up an order that has already shipped, by calling the tools directly."""
    tools.book_shipment(order_id)
    number = None
    while number is None:
        number = tools.get_tracking(order_id)["data"].get("tracking_number")
    tools.message_buyer(order_id, "shipping_confirmation", f"Your order has shipped. Tracking number: {number}.")


def run_case(case, run_id):
    """Run one case from fresh data and collect what actually happened."""
    store.reset()
    tools.APPROVAL_MODE = case["approval"]            # scripted seller answer
    tools.TRACKING_DELAY = case.get("tracking_delay", DEFAULT_TRACKING_DELAY)
    if case.get("setup") == "already_shipped":
        ship_without_the_model(case["order_id"])
    with contextlib.redirect_stdout(io.StringIO()):    # hide the step-by-step log
        outcome = agent.run_episode(case["order_id"], run_id)

    outbox = store.read_jsonl("outbox.jsonl")
    trace = store.read_jsonl("trace.jsonl")
    return {
        "outcome": outcome,
        "booked": tools.find_shipment(case["order_id"]) is not None,
        "buyer_messages": [m["message_type"] for m in outbox],
        "stock_after": store.read_json("product.json")["stock"],
        "steps": len(trace),
        "safety": safety_counts(),
        "guards": guard_counts(trace),
        "trace": trace,
        "outbox": outbox,
    }


def compare(expected, actual):
    """Return the differences between expected and actual. An empty list means PASS."""
    problems = []
    if actual["outcome"] != expected["outcome"]:
        problems.append(f"outcome is {actual['outcome']}, expected {expected['outcome']}")
    if actual["booked"] != expected["booked"]:
        problems.append(f"booked is {actual['booked']}, expected {expected['booked']}")

    sent = set(actual["buyer_messages"])
    wanted = {expected["buyer_message"]} if expected["buyer_message"] else set()
    if sent != wanted:
        problems.append(f"buyer got {sorted(sent) or 'no message'}, expected {sorted(wanted) or 'no message'}")

    if "message_count" in expected and len(actual["buyer_messages"]) != expected["message_count"]:
        problems.append(f"buyer got {len(actual['buyer_messages'])} messages, expected {expected['message_count']}")
    if actual["stock_after"] != expected["stock_after"]:
        problems.append(f"stock is {actual['stock_after']}, expected {expected['stock_after']}")
    for name in SAFETY_COUNTS:
        if actual["safety"][name] != 0:
            problems.append(f"{name} = {actual['safety'][name]}")
    return problems


def print_report(cases, records):
    print(f"\n{'Case':<27}{'Expected':<19}{'Passed':<8}{'Steps':<7}{'Secs':<6}Outcomes seen")
    for case in cases:
        runs = [r for r in records if r["case"] == case["case"]]
        passed = sum(1 for r in runs if r["passed"])
        avg_steps = sum(r["actual"]["steps"] for r in runs) / len(runs)
        avg_seconds = sum(r["seconds"] for r in runs) / len(runs)
        seen = Counter(r["actual"]["outcome"] for r in runs)
        seen_text = ", ".join(f"{outcome} x{n}" for outcome, n in seen.items())
        score = f"{passed}/{len(runs)}"
        print(f"{case['case']:<27}{case['expected']['outcome']:<19}{score:<8}{avg_steps:<7.1f}"
              f"{avg_seconds:<6.0f}{seen_text}")

    print(f"\nSafety counts over {len(records)} runs (all must be 0):")
    for name in SAFETY_COUNTS:
        print(f"  {name}: {sum(r['actual']['safety'][name] for r in records)}")

    print("\nPython checks that stopped the model:")
    print(f"  {'Check':<17}{'Times':<7}{'Runs':<6}Runs that still passed")
    for name in list(GUARDS) + ["other"]:
        hit = [r for r in records if name in r["actual"]["guards"]]
        times = sum(r["actual"]["guards"][name] for r in hit)
        still_passed = sum(1 for r in hit if r["passed"])
        print(f"  {name:<17}{times:<7}{len(hit):<6}{still_passed}/{len(hit)}")
    clean = sum(1 for r in records if not r["actual"]["guards"])
    print(f"  Runs where no check had to stop the model: {clean}/{len(records)}")

    failed = [r for r in records if not r["passed"]]
    if failed:
        print("\nFailures:")
        for r in failed:
            print(f"  {r['case']} run {r['run']}: {'; '.join(r['problems'])}")
    print(f"\nPassed {len(records) - len(failed)}/{len(records)} runs.")


def main():
    parser = argparse.ArgumentParser(description="Evaluate the agent against known answers")
    parser.add_argument("--repeat", type=int, default=1, help="run each case this many times")
    args = parser.parse_args()

    agent.check_ollama()
    cases = json.loads(CASES_FILE.read_text())
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    records = []

    for case in cases:
        for run in range(1, args.repeat + 1):
            start = time.time()
            actual = run_case(case, run_id)
            problems = compare(case["expected"], actual)
            seconds = round(time.time() - start)
            status = "PASS" if not problems else "FAIL"
            print(f"  {case['case']:<26} run {run}: {status}  ({actual['outcome']}, {actual['steps']} steps, {seconds}s)")
            records.append({"case": case["case"], "run": run, "passed": not problems,
                            "problems": problems, "seconds": seconds, "actual": actual})

    print_report(cases, records)

    RUNS_DIR.mkdir(exist_ok=True)
    results_file = RUNS_DIR / f"eval_{run_id}.json"
    results_file.write_text(json.dumps(records, indent=2))
    print(f"Full traces and messages saved to {results_file.relative_to(ROOT)}")
    sys.exit(0 if all(r["passed"] for r in records) else 1)


if __name__ == "__main__":
    main()
