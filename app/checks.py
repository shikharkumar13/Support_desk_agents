"""
Exact checks on a draft. They compare it with what the tools really returned (tool_log),
not with what an agent says they returned.
"""

import re
from decimal import Decimal

NUMBER = r"\d[\d,]*(?:\.\d+)?"
AMOUNT = re.compile(rf"(?:\$|\bUSD)\s*({NUMBER})|({NUMBER})\s*(?:dollars?\b|USD\b)", re.I)
ORDER_ID = re.compile(r"\bA\d{4,}\b", re.I)


def amounts(text):
    """Return every dollar amount in the text: $64, $64.00, 64 dollars, USD 64."""
    return {Decimal((a or b).replace(",", "")) for a, b in AMOUNT.findall(text)}


def python_checks(draft, triage, tool_log):
    """Return a list of problems found in the draft. An empty list means it passed."""
    problems = []
    good = [c for c in tool_log if not c["result"].startswith("Error")]
    found_orders = {c["input"] for c in good if c["agent"] == "order"}

    known = set().union(*(amounts(c["result"]) for c in good))
    for amount in sorted(amounts(draft["reply"]) - known):
        problems.append(f"The amount ${amount} is not in any tool result")

    for order_id in sorted({o.upper() for o in ORDER_ID.findall(draft["reply"])} - found_orders):
        problems.append(f"Order number {order_id} was not found for this customer. "
                        "Don't mention the number")

    decisions = {"yes" if c["result"].startswith("allowed") else "no"
                 for c in good if c["tool"] == "check_refund"}
    if len(decisions) > 1:
        problems.append("The message covers orders with different refund decisions")
    else:
        expected = decisions.pop() if decisions else "not_discussed"
        if draft["refund"] != expected:
            problems.append(f"The refund answer is {draft['refund']}, but should be {expected}")

    if "order" in triage["topics"] and triage["order_id"]:
        looked_up = {c["input"] for c in tool_log if c["tool"] == "get_order"}
        if triage["order_id"] not in looked_up:
            problems.append(f"Order {triage['order_id']} was never looked up")
    return problems
