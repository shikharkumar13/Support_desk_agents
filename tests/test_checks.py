import pytest

from app.checks import python_checks

TRIAGE = {"topics": ["order"], "order_ids": ["A1001"]}
GET = {"agent": "order", "tool": "get_order", "input": "A1001", "result": "Trail backpack, $89.00, delivered 5 days ago"}
YES = {"agent": "order", "tool": "check_refund", "input": "A1001", "result": "allowed: full refund of $89.00, day 5 of 30"}
NO = {**YES, "result": "not allowed: delivered 45 days ago, and the limit is 30 days"}
MISSING = {**GET, "result": "Error: no order A1001 for this customer."}


def check(reply, refund, log, triage=TRIAGE):
    return python_checks({"reply": reply, "refund": refund}, triage, log)


def test_a_correct_draft_passes():
    assert check("Order A1001 can be refunded in full: $89.00.", "yes", [GET, YES]) == []
    assert check("You would get $89 back.", "yes", [GET, YES]) == []


@pytest.mark.parametrize("amount", ["$99.00", "$ 99", "99 dollars", "USD 99", "$1,089.00"])
def test_invented_amount(amount):
    problems = check(f"You get {amount}.", "yes", [GET, YES])
    assert len(problems) == 1 and "not in any tool result" in problems[0]


def test_wrong_refund_answer():
    assert "should be no" in check("Yes!", "yes", [GET, NO])[0]
    assert "should be yes" in check("Sorry, no.", "no", [GET, YES])[0]
    assert "should be yes" in check("Hello.", "not_discussed", [GET, YES])[0]
    assert "should be not_discussed" in check("Yes!", "yes", [GET])[0]


def test_unknown_order_number():
    assert "A1002" in check("Order a1002 is fine.", "not_discussed", [GET])[0]
    assert "A1001" in check("There is no order A1001.", "not_discussed", [MISSING])[0]
    assert check("I couldn't find that order.", "not_discussed", [MISSING]) == []


def test_order_never_looked_up():
    assert "never looked up" in check("Hello.", "not_discussed", [])[0]
    assert check("Hello.", "not_discussed", [], {"topics": ["order"], "order_ids": []}) == []


def test_every_order_must_be_looked_up():
    both = {"topics": ["order"], "order_ids": ["A1001", "A1002"]}
    assert check("Hello.", "not_discussed", [GET], both) == ["Order A1002 was never looked up"]
    assert check("Hello.", "not_discussed", [GET, {**GET, "input": "A1002"}], both) == []


def test_two_orders_with_different_decisions():
    assert "different refund decisions" in check("Yes and no.", "yes", [GET, YES, {**NO, "input": "A1002"}])[0]
