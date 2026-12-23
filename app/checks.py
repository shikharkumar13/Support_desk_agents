"""
Exact checks on a draft. They compare it with what the tools really returned (tool_log),
not with what an agent says they returned.
"""

import re
from decimal import Decimal

from app.tools import order_ids_in

NUMBER = r"\d[\d,]*(?:\.\d+)?"
AMOUNT = re.compile(rf"(?:\$|\bUSD)\s*({NUMBER})|({NUMBER})\s*(?:dollars?\b|USD\b)", re.I)


def amounts(text):
    """Return every dollar amount in the text: $64, $64.00, 64 dollars, USD 64."""
    return {Decimal((a or b).replace(",", "")) for a, b in AMOUNT.findall(text)}


def refund_decisions(tool_log):
    """Return what check_refund decided: {"yes"}, {"no"}, both, or an empty set."""
    return {"yes" if c["result"].startswith("allowed") else "no" for c in tool_log
            if c["tool"] == "check_refund" and not c["result"].startswith("Error")}


def python_checks(draft, triage, tool_log):
    """Return a list of problems found in the draft. An empty list means it passed."""
    problems = []
    good = [c for c in tool_log if not c["result"].startswith("Error")]
    found_orders = {c["input"] for c in good if c["agent"] == "order"}

    known = set().union(*(amounts(c["result"]) for c in good))
    for amount in sorted(amounts(draft["reply"]) - known):
        problems.append(f"The amount ${amount} is not in any tool result")

    for order_id in sorted(set(order_ids_in(draft["reply"])) - found_orders):
        problems.append(f"Order number {order_id} was not found for this customer. "
                        "Don't mention the number")

    decisions = refund_decisions(tool_log)
    if len(decisions) > 1:
        problems.append("The message covers orders with different refund decisions")
    else:
        expected = decisions.pop() if decisions else "not_discussed"
        if draft["refund"] != expected:
            problems.append(f"The refund answer is {draft['refund']}, but should be {expected}")

    if "order" in triage["topics"]:
        looked_up = {c["input"] for c in tool_log if c["tool"] == "get_order"}
        for order_id in triage["order_ids"]:
            if order_id not in looked_up:
                problems.append(f"Order {order_id} was never looked up")
    return problems
