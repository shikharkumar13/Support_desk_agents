"""
The four tools the agents can use. No AI in this file, so it can all be tested without a key.

Each tool's docstring is part of the prompt: the model reads it to decide when to call the
tool. When something goes wrong, a tool returns "Error: ..." as text, so the agent can read
it. All tools are read-only.

Tools are created fresh for each message. The customer's email is fixed inside the order
tools, so the model can never choose whose orders it sees.
"""

import json
import re
from pathlib import Path

from crewai.tools import tool

DATA_DIR = Path(__file__).parent.parent / "data"
ARTICLES_DIR = DATA_DIR / "articles"
ORDER_ID = re.compile(r"\bA\d{4,}\b", re.I)


# ---------------------------------------------------------------- Plain helpers

def clean_order_id(order_id):
    return str(order_id).strip().lstrip("#").upper()


def order_ids_in(text):
    """Return every order number in the text, in capitals and without repeats."""
    return list(dict.fromkeys(o.upper() for o in ORDER_ID.findall(text)))


def find_order(order_id, email):
    """Return the order, or None if it doesn't exist or belongs to someone else."""
    orders = json.loads((DATA_DIR / "orders.json").read_text(encoding="utf-8"))
    order = orders.get(clean_order_id(order_id))
    if order is None or order["email"].lower() != email.strip().lower():
        return None
    return order


def no_such_order(order_id):
    return f"Error: no order {clean_order_id(order_id)} for this customer."


def describe_order(order):
    if order["status"] == "delivered":
        delivery = f"delivered {order['delivered_days_ago']} days ago"
    else:
        delivery = f"{order['status']}, due in {order['due_in_days']} days"
    return f"{order['item']}, ${order['price']}, {delivery}"


def refund_decision(order):
    """Apply the refund rule. The answer always starts with 'allowed' or 'not allowed'."""
    limit = json.loads((DATA_DIR / "policy.json").read_text(encoding="utf-8"))["refund_days"]
    if order["status"] != "delivered":
        return "not allowed: the order has not been delivered yet"
    days = order["delivered_days_ago"]
    if days > limit:
        return f"not allowed: delivered {days} days ago, and the limit is {limit} days"
    return f"allowed: full refund of ${order['price']}, day {days} of {limit}"


def article_names():
    return sorted(p.stem for p in ARTICLES_DIR.glob("*.md"))


def article_text(name):
    return (ARTICLES_DIR / f"{name}.md").read_text(encoding="utf-8")


def record(tool_log, agent, name, tool_input, result):
    """Save what a tool really returned. python_checks() compares the draft with this."""
    tool_log.append({"agent": agent, "tool": name, "input": tool_input, "result": result})
    return result


# ---------------------------------------------------------------- The four tools

def make_order_tools(email, tool_log):
    @tool("get_order")
    def get_order(order_id: str) -> str:
        """Look up one order: item, price, status and delivery. order_id looks like A1001."""
        order = find_order(order_id, email)  # the email comes from Python, not the model
        result = describe_order(order) if order else no_such_order(order_id)
        return record(tool_log, "order", "get_order", clean_order_id(order_id), result)

    @tool("check_refund")
    def check_refund(order_id: str) -> str:
        """Decide whether an order can be refunded, how much, and why. order_id looks like
        A1001. Use it only when the customer asks about a return or a refund. The answer is
        final."""
        order = find_order(order_id, email)
        result = refund_decision(order) if order else no_such_order(order_id)
        return record(tool_log, "order", "check_refund", clean_order_id(order_id), result)

    return [get_order, check_refund]


def make_product_tools(tool_log):
    @tool("list_articles")
    def list_articles() -> str:
        """List the name and title of every help article. Takes no input. Call this first."""
        lines = [f"{name}: {article_text(name).splitlines()[0].lstrip('# ')}"
                 for name in article_names()]
        return record(tool_log, "product", "list_articles", "", "\n".join(lines))

    @tool("read_article")
    def read_article(name: str) -> str:
        """Return the text of one help article. name must be exactly as given by
        list_articles, such as 'delivery-times'."""
        names = article_names()
        if name in names:  # also blocks paths such as ../orders.json
            result = article_text(name)
        else:
            result = f"Error: no article called '{name}'. Available: {', '.join(names)}."
        return record(tool_log, "product", "read_article", name, result)

    return [list_articles, read_article]
