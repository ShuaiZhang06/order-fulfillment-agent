"""
run.py - command-line entry point.

    python run.py                  chat mode: the model works out which orders you mean
    python run.py --parser regex   chat mode with the mini project's regex instead of the model
    python run.py --reset          copy the seed data into state/ (start fresh)
    python run.py --order 1001     process one order; the seller approves in the terminal
    python run.py --all            process every order whose status is "new"
"""
import argparse
from datetime import datetime

import agent
import store
import understand

MAX_QUESTIONS = 3   # clarifying questions in a row before starting over


def new_order_ids():
    return [o["order_id"] for o in store.read_json("orders.json") if o["status"] == "new"]


def process(order_ids, run_id):
    """Run the agent on each order, then print a short summary."""
    outcomes = {}
    for order_id in order_ids:
        print(f"\n========== Order {order_id} ==========")
        outcomes[order_id] = agent.run_episode(order_id, run_id)

    print("\n========== Summary ==========")
    for order_id, outcome in outcomes.items():
        print(f"  Order {order_id}: {outcome}")
    print("  Records: state/trace.jsonl, state/outbox.jsonl, state/shipments.json")


def chat(run_id, parser="model"):
    """Chat mode. The seller types a request; the agent works out which orders it means."""
    print('Chat mode. Type a request such as "check order 1001", or: all, reset, quit')
    history = []   # (seller text, question) pairs while a clarification is going on

    while True:
        try:
            text = input("\nseller> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        command = text.lower()
        if command == "":
            continue
        if command in ["quit", "exit"]:
            break
        if command == "reset":
            store.reset()
            history = []
            print("State reset from data/seed/.")
            continue
        if command == "all":
            process(new_order_ids(), run_id)
            continue

        if parser == "regex":
            decision = understand.regex_understand(text)
        else:
            decision = understand.model_understand(text, history)

        if decision["intent"] == "process":
            history = []
            reason = f"  ({decision['reason']})" if decision["reason"] else ""
            print(f"Understood: process order {', '.join(decision['order_ids'])}.{reason}")
            process(decision["order_ids"], run_id)
        elif decision["intent"] == "ask_seller":
            print("agent> " + decision["reply"])
            history.append((text, decision["reply"]))
            if len(history) >= MAX_QUESTIONS:
                # Too many questions in a row: start over rather than keep guessing.
                history = []
                print("agent> Let's start over. Please give the order number.")
        else:   # no_action
            history = []
            print("agent> " + decision["reply"])


def main():
    parser = argparse.ArgumentParser(description="Order fulfillment agent")
    parser.add_argument("--reset", action="store_true", help="copy the seed data into state/")
    parser.add_argument("--order", help="process one order, for example 1001")
    parser.add_argument("--all", action="store_true", help="process every order whose status is new")
    parser.add_argument("--parser", choices=["model", "regex"], default="model",
                        help="how chat mode works out which orders you mean")
    args = parser.parse_args()

    if args.reset or not store.STATE_DIR.exists():
        store.reset()
        print("State reset from data/seed/.")
    if args.reset and not args.order and not args.all:
        return   # --reset on its own only resets

    agent.check_ollama()
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")

    if args.order:
        process([args.order], run_id)
    elif args.all:
        process(new_order_ids(), run_id)
    else:
        chat(run_id, args.parser)


if __name__ == "__main__":
    main()
