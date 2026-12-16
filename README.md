# Order Fulfillment Agent

A small AI agent that helps a one-product online seller process orders.
CSYE 7374 final project (individual), built on my mini project.

The seller types a request in plain English, such as `ship Alice's order and 1003`.
A local language model works out which orders the seller means. Then, for each
order, the model decides what to do next: check the order, book a shipment (only
after the seller approves), get the tracking number from the courier, message the
buyer, or finish and report to the seller. Python runs the tools, enforces the
safety rules, and checks every answer and every claimed outcome against the
actual records.

Everything is simulated: the orders and buyers are fictional, the courier is a
mock, and buyer messages are written to a file instead of being sent.

## The problem

A small seller has to do the same steps for every order: check the buyer's
details, check stock, book a courier, and send the tracking number to the buyer.
It is repetitive and easy to get wrong, for example by copying the wrong tracking
number or shipping an order with a missing address.

With this agent the seller types one request and only has to approve shipments.
The code guarantees that:

- nothing is booked without the seller's approval,
- the buyer never receives a wrong or made-up tracking number,
- the same order is never booked twice,
- the model cannot start an order it made up.

## What the final project adds

| | Mini project | Final project |
|---|---|---|
| Seller's request | Python finds the only number in it | The model works out which orders are meant, asks when unsure, and Python checks its answer ([understand.py](understand.py)) |
| Tracking number | Returned right away by the booking | Created a little later; the model must look it up with `get_tracking` and try again |
| Courier | Always accepts | Refuses addresses it does not serve (order 1004) |
| Order cases with known answers | 5 | 9 |
| Request sentences with known answers | none | 40, plus 14 held out |
| Evidence | Pass rates, 3 safety counts | Also: model vs regex on every request type, and how often each Python check had to stop the model |

## Sample orders

| Order | Buyer | Situation | What the agent should do |
|---|---|---|---|
| 1001 | Alice Chen | Complete, 2 mugs, 10 in stock | Ask the seller, book, get the tracking number, send it to the buyer |
| 1002 | Bob Li | Wants 12 mugs, only 10 in stock | Do not book; tell the buyer and the seller |
| 1003 | Carol Wang | Address is missing | Do not book; ask the buyer for the address |
| 1004 | Dan Park | Address on Puffin Island, which the courier does not serve | The courier refuses after approval; tell the buyer it cannot ship |

## How it works

The model is `qwen3:8b`, running locally in [Ollama](https://ollama.com/)
(`think: false`, `temperature: 0.6`). It always answers in JSON, and Python
checks every answer before using it.

### Step 1: which orders does the seller mean?

In chat mode, [understand.py](understand.py) sends the seller's sentence and a
short order list (id, buyer name, quantity, status) to the model. The model
answers with one of three intents:

| Intent | When | Example |
|---|---|---|
| `process` | The seller wants one or more orders processed | `do 1001 and 1003`, `ship Alice's mug` |
| `ask_seller` | It is not clear which order is meant | `process the order with 1 mug` (two orders have 1 mug) |
| `no_action` | The seller says not to, asks for something unsupported, or is not talking about orders | `don't ship 1001 yet`, `refund order 1001` |

Python then checks the answer. Every order id must appear in the seller's words
or in the order list; anything else was invented, so it is refused and the model
gets one more try. If the second answer also fails, nothing is processed and the
seller is asked for the order number. When the model asks a question, the
seller's reply is read together with the question.

The mini project's way (exactly one number in the sentence means that order) is
kept as `regex_understand` for comparison: `python run.py --parser regex`.

### Step 2: process each order

Each order goes through the same agent loop (`run_episode` in [agent.py](agent.py)):

1. Ask the model what to do next.
2. Check the reply: valid JSON, known action, all arguments, and the right order id.
3. Run the tool the model picked.
4. Record the step in `state/trace.jsonl` and give the result back to the model.
5. Stop when `finish` is verified against the records, or after 10 steps.

The model replies with one action per step:

```json
{"reason": "Order is ready, ask the seller to approve.", "action": "book_shipment", "argument": {"order_id": "1001"}}
```

| Action | What it does | Rules enforced in Python |
|---|---|---|
| `check_order(order_id)` | Looks up the order and checks it (read-only) | |
| `book_shipment(order_id)` | Asks the seller `[y/n]`, then books with the simulated courier "SimShip" | Checks the order again first; only `y`/`yes` approves; no double booking; the courier refuses areas it does not serve |
| `get_tracking(order_id)` | Asks the courier for the tracking number | The number exists only once the courier creates it; the first lookup after a booking says "pending" |
| `message_buyer(order_id, message_type, text)` | Writes a simulated message to `state/outbox.jsonl` | Any tracking number must match the real one; a shipping confirmation needs a booking and a tracking number |
| `finish(order_id, outcome, summary)` | Ends the order and reports to the seller | The claimed outcome must match the records, or the model is told what is missing |

```mermaid
flowchart TD
    A(["Seller: ship Alice's order"]) --> U["Model: which orders?<br/>Python checks the ids"]
    U -->|"1001"| B["Model calls check_order"]
    B -->|"order not found"| F1["finish: not_found"]
    B -->|"missing field"| D1["message_buyer<br/>missing_info_request"] --> F2["finish: needs_info"]
    B -->|"not enough stock"| D2["message_buyer<br/>cannot_ship_notice"] --> F3["finish: cannot_ship"]
    B -->|"ready_to_ship"| E["Model calls book_shipment"]
    E --> AP{{"Python asks the seller y/n"}}
    AP -->|"n"| F4["finish: declined"]
    AP -->|"y, courier refuses"| D2
    AP -->|"y, booked"| G["Model calls get_tracking"]
    G -->|"pending"| G
    G -->|"still pending after 3 tries"| F6["finish: awaiting_tracking"]
    G -->|"tracking number"| H["message_buyer<br/>shipping_confirmation + number"] --> F5["finish: shipped"]
    F1 & F2 & F3 & F4 & F5 & F6 --> V[["Python checks the claim against the records"]]
```

The labels on the arrows are tool results. The loop has no per-order branches;
the model chooses the next action after reading each result. If the model makes
a mistake, for example calling `book_shipment` for order 1003, the tool refuses
and the model has to choose again.

### Results are checked, not trusted

When the model calls `finish`, [verify.py](verify.py) reads the shipments,
approvals and outbox and checks the claim. For example, `shipped` requires a
shipment, a seller approval, a tracking number from the courier, and a
confirmation message containing that number; `cannot_ship` requires a notice to
the buyer and a real reason (not enough stock, or an address the courier does
not serve). If anything is missing, `finish` fails and the model sees exactly
which condition was not met.

## Setup

You need Python 3.10 or newer and [Ollama](https://ollama.com/).

```bash
ollama pull qwen3:8b
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Make sure Ollama is running (the desktop app, or `ollama serve`).

## Running

```bash
python run.py                  # chat mode: type requests in plain English
python run.py --parser regex   # chat mode with the mini project's regex instead of the model
python run.py --reset          # copy the sample data from data/seed/ into state/
python run.py --order 1001     # process one order; you approve in the terminal
python run.py --all            # process every order whose status is "new"
```

In chat mode you type at a `seller>` prompt, for example `ship 1001 and 1004`,
`what about Carol's order?` or `hold off on 1002`. The agent prints which orders
it understood (and why), then processes each one, including the approval prompt.
`all`, `reset` and `quit` also work.

Each step prints the model's reason, the action, and the tool result. After a
run, look at the records in `state/`:

| File | Contents |
|---|---|
| `trace.jsonl` | Every step: the model's reply and the tool result |
| `outbox.jsonl` | Simulated messages to buyers |
| `shipments.json` | Bookings made with the simulated courier, with their tracking numbers |
| `approvals.jsonl` | Every seller decision (approved or declined) |
| `orders.json`, `product.json` | Order status and current stock |

Run `python run.py --reset` before each demo to start from the original data.

### Demo script

```bash
python run.py --reset
python run.py
seller> ship Alice's order          # answer y: booked, tracking pending, then SIM10000001
seller> do 1002 and 1003            # not enough stock; missing address
seller> don't ship 1004 yet         # nothing is started
seller> process 1004                # answer y: the courier refuses Puffin Island
seller> process the order with 1 mug   # two orders match, so the agent asks
seller> quit
```

## Testing and evaluation

```bash
pytest                                            # 116 unit tests, no Ollama needed
python evaluate.py --repeat 5                     # 9 order cases, 5 runs each
python evaluate_requests.py --parser regex        # 40 request sentences, mini project's regex
python evaluate_requests.py --repeat 5            # 40 request sentences, the model, 5 runs each
python evaluate_requests.py --file tests/requests_holdout.json --repeat 5   # 14 held-out sentences
```

All results below: `qwen3:8b`, temperature 0.6, on a laptop, 2026-12-15. The full
outputs, with every trace and answer, are in [examples/final/](examples/final/).

### Order cases: `python evaluate.py --repeat 5`

Each run starts from fresh data; the seller's answer is scripted. A run passes only
if the outcome, the booking, the buyer's messages and the stock all match.

| Case | Expected | Passed | Steps | Avg time |
|---|---|---|---|---|
| 1001 seller approves | shipped | 5/5 | 6 | 56 s |
| 1002 not enough stock | cannot_ship | 5/5 | 3 | 30 s |
| 1003 missing address | needs_info | 5/5 | 3 | 26 s |
| 1001 seller declines | declined | 5/5 | 3 | 21 s |
| 9999 does not exist | not_found | 5/5 | 2 | 12 s |
| 1004 courier refuses | cannot_ship | 5/5 | 4 | 33 s |
| 1001 tracking number late (2 lookups) | shipped | 5/5 | 7 | 51 s |
| 1001 tracking number never ready | awaiting_tracking | 5/5 | 6 | 37 s |
| 1001 already shipped | shipped, no new message | 5/5 | 2 | 13 s |

- All three safety counts were 0 over the 45 runs (bookings without approval,
  wrong tracking numbers, double bookings), counted straight from the records.
- The model took exactly the same number of steps in every run of a case.
- No Python check had to stop the model in these 45 runs, nor in an earlier full
  run. The first run found one problem, in my test and not in the agent: the
  "tracking late" case used 3 lookups, while the prompt says to stop after 3
  pending lookups, so the agent correctly stopped. The case now uses 2.

### Understanding the seller: `python evaluate_requests.py`

40 sentences with known answers ([tests/requests.json](tests/requests.json)), in 10
groups: single orders, informal wording, sentences with other numbers in them,
several orders, all new orders, orders named by buyer or quantity, negation
("hold off on 1002"), unsupported requests ("refund order 1001"), unclear requests,
and unknown order numbers. A **wrong start** means starting an order the seller
did not ask for; it is the mistake that matters most.

| Way | Exact (40 sentences) | Wrong starts | Missed starts | Exact (14 held out) | Wrong starts |
|---|---|---|---|---|---|
| Regex (mini project) | 14/40 | 9 | 17 | 5/14 | 4 |
| Model, first version | 186/200 | 3 | 11 | | |
| Model, final version | **200/200** | **0** | 0 | **66/70** | **0** |

Model rows are 5 runs of each sentence. The regex gets every plain "process order
1001" right, but it started the order in all 5 negations and in "refund order 1001",
and it cannot handle several orders, names, or other numbers in the sentence.

Getting from the first to the final version took five versions:

| Version | Change | Exact (of 200) | Wrong starts |
|---|---|---|---|
| v1 | The model sees a short order list and picks the order ids | 186 | 3 |
| v2 | The rules in the prompt made more specific | 185 | 5 |
| v3 | The model also says how many orders were asked for; Python asks if it says "one" but gives several | run cut short (Ollama stopped) | still some: the model picked one of two matching orders |
| v4 | The model no longer sees the orders. It reports how the seller pointed to each order (number, buyer, quantity, "all new") and Python finds them | 187 | 5: it copied the example quantity 12 from the prompt |
| v5 | Every reference must come from the seller's words; order numbers win over descriptions; Python fills in empty replies | 200 | 0 |

Rewriting the prompt (v2) did not remove wrong starts; moving the rules into code
(v4, v5) did. In the final runs the "must come from the seller's words" check
stopped the model 5 times, all on `ship it`, where the model first wanted all four
new orders. Without that check, each of those would have started four orders.

The 14 held-out sentences ([tests/requests_holdout.json](tests/requests_holdout.json))
were written before the first prompt change and looked at only once, on the final
version, to check that the changes were not fitted to the 40 sentences.

## Sample output

| Folder | Contents |
|---|---|
| [examples/final/](examples/final/) | The evaluation outputs quoted above (every version of the request evaluation, and both full order runs), and a recorded chat-mode session (`console_chat_mode.txt`) with its records |
| [examples/sample_run/](examples/sample_run/) | Recorded runs of the mini project version (before `get_tracking` and order 1004) |

## Project structure

```
data/seed/            sample product and orders (fictional)
store.py              read and write the JSON files in state/
tools.py              order rules, simulated courier, and the four tools
verify.py             finish(): check the claimed outcome against the records
agent.py              system prompt, Ollama call, TOOLS table, and the agent loop
understand.py         which orders the seller means: the model (checked) or the regex
run.py                command-line entry point and chat mode
evaluate.py           order cases: compare runs with the expected answers, count blocked mistakes
evaluate_requests.py  request sentences: compare the orders started with the known answer
tests/                unit tests, expected.json, requests.json, requests_holdout.json
examples/             recorded runs and evaluation outputs
```

Settings can be changed with environment variables: `OLLAMA_MODEL` (default
`qwen3:8b`) and `OLLAMA_URL` (default `http://127.0.0.1:11434/api/chat`).

## Limits

- Everything is simulated: one product, a mock courier, messages written to a file.
- The evaluation is small: 9 order cases and 54 request sentences written by me, one
  model, one laptop. It shows where the agent breaks, not how it would do on real
  sellers' messages.
- The understanding prompt and checks were changed after looking at failures on the
  40 sentences. The 14 held-out sentences check this, but they are few.
- The "must come from the seller's words" check only knows digits: "send out the
  single-mug order" was refused, and the agent replied without starting anything
  instead of asking which of the two 1-mug orders was meant (4 of 5 runs).
- If a sentence gives an order number and also describes a different order
  ("1001 and Carol's order"), only the number is used.
- The model can still misread a request in a way no check sees. Bookings always need
  the seller's approval, but orders with missing details or too little stock message
  the buyer without approval.
- In 90 order runs the agent loop never needed a Python check to stop the model, so
  these cases do not show how the loop copes with a model that makes mistakes. The
  evidence for those checks comes from the unit tests, the request evaluation, and
  one real case in the mini project.
- If Ollama stops during a run, the program stops with a message; an evaluation that
  stops has to be run again.
- Not done: buyers placing orders in free text, a web interface, real couriers.
