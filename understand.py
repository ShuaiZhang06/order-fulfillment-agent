"""
understand.py - work out which orders the seller's request is about.

There are two ways to do it, and both return the same kind of answer:

    regex_understand(text)             the mini project's way: exactly one number = that order
    model_understand(text, history)    the model reads the words, Python finds the orders

The answer is a dict:
    {"intent": "process" | "ask_seller" | "no_action", "order_ids": [...], "reply": "...", ...}

The work is split the same way as in the agent loop: the model handles the
language, Python handles the facts. The model only reports how the seller
pointed to each order (an order number, a buyer's name, a quantity, or "all new
orders"). It never sees the order table. Python checks that each of these came
from the seller's words, looks the orders up, and when a name or quantity matches
no order or several orders, it asks the seller instead of guessing. Each order
found still goes through the normal agent loop in agent.py.
"""
import json
import re

import agent
import store

INTENTS = ["process", "ask_seller", "no_action"]
MAX_TRIES = 2   # if the model's answer fails the checks, it gets one more try
GIVE_UP = "Sorry, I could not tell which order you mean. Please give the order number."
# Used when the model leaves reply empty; not worth asking the model again for.
DEFAULT_REPLY = {
    "ask_seller": "Which order do you mean? Please give the order number.",
    "no_action": "OK, I have not started any order.",
}

PROMPT = """You read one request from the seller of a small online shop that sells mugs,
and say which orders it is about. You do not process orders yourself:
another assistant does that after you, and it asks the seller before anything ships.

Processing an order means: check it, book the courier if the seller approves, and message the buyer.
"Check", "look at", "handle", "ship", "deal with" or "process" an order all mean: process it.

Choose one intent:
- process: the seller wants one or more orders processed.
- ask_seller: the seller did not say which order. Put a short question in reply.
- no_action: the seller says not to process an order (don't, hold, skip, not yet, leave it),
  asks for something this assistant cannot do (refund, cancel, change an order),
  or the request is not about processing orders. Explain briefly in reply.

For process, list in refs how the seller pointed to each order, using only the seller's words.
The kinds of ref (the values here are only examples):
- {"order_id": "1234"}   the seller gave an order number
- {"buyer": "Maria"}     the seller named the buyer
- {"quantity": 3}        the seller described the order by how many mugs it has
- {"all_new": true}      the seller asked for all new orders
You cannot see the orders, and you do not need to: the shop's code finds the orders from refs.
If the seller names the buyer, use a buyer ref; do not ask for the order number.
Use one ref per order. Places, streets, stock and prices are not refs.

Reply with JSON only, in exactly this format:
{"reason": "<one short sentence>", "intent": "<intent>", "refs": [<refs>], "reply": "<text for the seller, or empty>"}"""


def answer(intent, order_ids, reply, reason="", rejected=None, refs=None):
    """Build the answer that both ways of understanding return."""
    return {"intent": intent, "order_ids": order_ids, "reply": reply,
            "reason": reason, "rejected": rejected or [], "refs": refs or []}


# ---------------------------------------------------------------------------
# The mini project's way: a regular expression
# ---------------------------------------------------------------------------

def regex_understand(text):
    """Process the order only if the request contains exactly one number."""
    numbers = re.findall(r"\d+", text)
    if len(numbers) == 1:
        return answer("process", numbers, "")
    return answer("ask_seller", [], "Please name one order number, for example: check order 1001")


# ---------------------------------------------------------------------------
# The final project's way: the model reads the words, Python finds the orders
# ---------------------------------------------------------------------------

def find_orders(ref, orders, seller_words):
    """Find the order ids one ref points to. Returns (ids, None), or (None, error for the model).

    Every ref must come from the seller's words. A number, name or "all" the
    seller never said was made up by the model (or copied from the prompt), so
    it is refused. Whether an order number exists is left to the agent loop.
    """
    numbers = re.findall(r"\d+", seller_words)
    words = re.findall(r"[a-z]+", seller_words.lower())
    invented = f"Invented ref {json.dumps(ref)}: the seller did not say it."

    if "order_id" in ref:
        order_id = str(ref["order_id"]).strip().lstrip("#")
        if order_id not in numbers:
            return None, f"Invented order id {order_id}: the seller did not say it."
        return [order_id], None
    if ref.get("all_new"):
        if not {"all", "every", "everything"} & set(words):
            return None, invented
        return [o["order_id"] for o in orders if o["status"] == "new"], None
    if "buyer" in ref:
        name = str(ref["buyer"]).strip().lower()
        if not name or name not in seller_words.lower():
            return None, invented
        return [o["order_id"] for o in orders if name in o["buyer_name"].lower()], None
    if "quantity" in ref:
        if str(ref["quantity"]) not in numbers:
            return None, invented
        return [o["order_id"] for o in orders if str(o["quantity"]) == str(ref["quantity"])], None
    return None, f"Unknown ref {json.dumps(ref)}. Use order_id, buyer, quantity or all_new."


def which_order(ref, found, orders):
    """The question to ask when a name or quantity does not point to exactly one order."""
    if not found:
        clue = ref.get("buyer") or f"{ref.get('quantity')} mug(s)"
        return f"I could not find an order for {clue}. Which order do you mean?"
    names = {o["order_id"]: o["buyer_name"] for o in orders}
    return "Which order do you mean: " + " or ".join(f"{i} ({names[i]})" for i in found) + "?"


def check_answer(raw, seller_words):
    """Check the model's answer and find the orders. Returns (answer, None) or (None, error)."""
    try:
        reply = json.loads(raw)
    except ValueError:
        return None, "Your reply was not valid JSON."
    if not isinstance(reply, dict):
        return None, "Your reply must be a JSON object with reason, intent, refs and reply."

    intent = reply.get("intent")
    refs = reply.get("refs") or []
    message = str(reply.get("reply") or "").strip()
    reason = reply.get("reason", "")
    if intent not in INTENTS:
        return None, f"Unknown intent '{intent}'. Choose one of: {', '.join(INTENTS)}."

    if intent != "process":
        return answer(intent, [], message or DEFAULT_REPLY[intent], reason), None

    if not isinstance(refs, list) or not all(isinstance(ref, dict) for ref in refs):
        return None, "refs must be a list of objects such as {\"order_id\": \"1234\"}."
    if not refs:   # the seller wants something processed but did not say what
        return answer("ask_seller", [], DEFAULT_REPLY["ask_seller"], reason), None
    # When the seller gave order numbers, those decide. Names and quantities in
    # the same sentence only describe those orders ("1004, it's 1 mug").
    if any("order_id" in ref for ref in refs):
        refs = [ref for ref in refs if "order_id" in ref]

    orders = store.read_json("orders.json")
    ids = []
    for ref in refs:
        found, error = find_orders(ref, orders, seller_words)
        if error:
            return None, error
        # A name or quantity that matches no order, or several orders, is a
        # question for the seller. Python asks instead of letting anyone guess.
        if not ref.get("all_new") and len(found) != 1:
            return answer("ask_seller", [], which_order(ref, found, orders),
                          "Python: the description does not match exactly one order.", refs=refs), None
        for order_id in found:
            if order_id not in ids:
                ids.append(order_id)

    if not ids:
        return answer("no_action", [], "There are no new orders to process.", reason, refs=refs), None
    return answer("process", ids, message, reason, refs=refs), None


def model_understand(text, history=()):
    """Ask the model what the seller wants.

    history holds (seller text, question) pairs from a clarification that is
    not finished yet, so the model can read the seller's answer in context.
    """
    messages = [{"role": "system", "content": PROMPT}]
    for seller_text, question in history:
        messages.append({"role": "user", "content": "Seller: " + seller_text})
        messages.append({"role": "assistant", "content": json.dumps(
            {"reason": "", "intent": "ask_seller", "refs": [], "reply": question})})
    messages.append({"role": "user", "content": "Seller: " + text})
    seller_words = " ".join([seller_text for seller_text, question in history] + [text])

    rejected = []
    for attempt in range(MAX_TRIES):
        raw = agent.ask_model(messages)
        result, error = check_answer(raw, seller_words)
        if error is None:
            result["rejected"] = rejected
            return result
        # Tell the model what was wrong and let it answer again.
        rejected.append(error)
        messages.append({"role": "assistant", "content": raw})
        messages.append({"role": "user", "content": "Problem: " + error + " Answer again."})

    # Still no usable answer: process nothing and ask for the order number.
    return answer("ask_seller", [], GIVE_UP, rejected=rejected)
