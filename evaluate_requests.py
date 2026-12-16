"""
evaluate_requests.py - how well is the seller's request understood?

Runs every sentence in tests/requests.json through one way of understanding
(the model, or the mini project's regex) and compares the orders it would start
with the known answer. Only the understanding step runs: no order is processed.

    python evaluate_requests.py                   the model, each sentence once
    python evaluate_requests.py --repeat 5        the model, each sentence 5 times
    python evaluate_requests.py --parser regex    the mini project's regex
    python evaluate_requests.py --file tests/requests_holdout.json
                                                  sentences kept aside while the prompt was changed
"""
import argparse
import json
import time
from datetime import datetime
from pathlib import Path

import agent
import store
import understand

ROOT = Path(__file__).parent
REQUESTS_FILE = ROOT / "tests" / "requests.json"
RUNS_DIR = ROOT / "runs"
METRICS = ["exact", "wrong_start", "missed_start", "needless_ask"]


def started(decision):
    """The orders that would actually be processed."""
    return set(decision["order_ids"]) if decision["intent"] == "process" else set()


def score(expected, got):
    """Compare one answer with the known answer. True means that thing happened."""
    wanted = started(expected)
    starts = started(got)
    return {
        "exact": got["intent"] == expected["intent"] and starts == wanted,
        # Started an order the seller did not ask for: the most serious mistake.
        "wrong_start": bool(starts - wanted),
        # Did not start an order the seller asked for: slow, but nothing wrong is done.
        "missed_start": bool(wanted - starts),
        "needless_ask": got["intent"] == "ask_seller" and expected["intent"] != "ask_seller",
    }


def print_report(categories, records):
    print(f"\n{'Category':<22}{'Runs':<6}{'Exact':<8}{'Wrong start':<13}{'Missed':<8}Needless ask")
    for category in categories + ["TOTAL"]:
        runs = [r for r in records if category in [r["category"], "TOTAL"]]
        counts = [sum(r["score"][m] for r in runs) for m in METRICS]
        print(f"{category:<22}{len(runs):<6}{counts[0]:<8}{counts[1]:<13}{counts[2]:<8}{counts[3]}")

    invented = sum(1 for r in records for e in r["got"]["rejected"] if e.startswith("Invented"))
    rejected = sum(len(r["got"]["rejected"]) for r in records)
    seconds = sum(r["seconds"] for r in records) / len(records)
    print(f"\nAnswers rejected by the Python checks: {rejected} (invented refs or order ids: {invented})")
    print(f"Average time per sentence: {seconds:.2f}s")

    mistakes = [r for r in records if not r["score"]["exact"]]
    if mistakes:
        print("\nNot exact:")
        for r in mistakes:
            got = r["got"]
            ids = ",".join(got["order_ids"])
            print(f"  run {r['run']}  {r['text']!r:<52} got {got['intent']} [{ids}]")


def main():
    parser = argparse.ArgumentParser(description="Evaluate how the seller's request is understood")
    parser.add_argument("--parser", choices=["model", "regex"], default="model")
    parser.add_argument("--repeat", type=int, default=1, help="run each sentence this many times")
    parser.add_argument("--file", default=str(REQUESTS_FILE), help="the sentences and their known answers")
    args = parser.parse_args()

    if args.parser == "model":
        agent.check_ollama()
    store.reset()   # the known answers assume the orders in data/seed/
    sentences = json.loads(Path(args.file).read_text())
    categories = list(dict.fromkeys(s["category"] for s in sentences))
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    records = []

    for run in range(1, args.repeat + 1):
        for s in sentences:
            start = time.time()
            if args.parser == "model":
                got = understand.model_understand(s["text"])
            else:
                got = understand.regex_understand(s["text"])
            seconds = round(time.time() - start, 2)
            result = score(s["expected"], got)
            mark = "ok" if result["exact"] else "--"
            print(f"  run {run} {mark} {s['text']!r:<52} {got['intent']} {got['order_ids']}")
            records.append({"run": run, "text": s["text"], "category": s["category"],
                            "expected": s["expected"], "got": got, "score": result, "seconds": seconds})

    # Show the default file as tests/requests.json, not as a path on this machine.
    shown = Path(args.file).relative_to(ROOT) if Path(args.file).is_relative_to(ROOT) else args.file
    print(f"\nParser: {args.parser}" + (f" ({agent.MODEL}, temperature {agent.TEMPERATURE})"
                                      if args.parser == "model" else "") + f", sentences: {shown}")
    print_report(categories, records)

    RUNS_DIR.mkdir(exist_ok=True)
    results_file = RUNS_DIR / f"requests_{args.parser}_{Path(args.file).stem}_{run_id}.json"
    results_file.write_text(json.dumps(records, indent=2))
    print(f"\nFull answers saved to {results_file.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
