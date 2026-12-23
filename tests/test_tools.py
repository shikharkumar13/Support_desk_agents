import pytest

from app import tools

ANNA = "anna@example.com"


def order_tools(email, log=None):
    return tools.make_order_tools(email, [] if log is None else log)


def test_get_order():
    get_order, _ = order_tools(ANNA)
    assert get_order.run(order_id="A1001") == "Trail backpack, $89.00, delivered 5 days ago"
    assert get_order.run(order_id=" #a1001 ") == "Trail backpack, $89.00, delivered 5 days ago"


def test_order_on_its_way():
    get_order, _ = order_tools("carla@example.com")
    assert get_order.run(order_id="A1003") == "Headlamp, $35.00, shipped, due in 2 days"


def test_someone_elses_order_looks_like_a_missing_one():
    for t in order_tools("mallory@example.com"):
        assert t.run(order_id="A1001") == "Error: no order A1001 for this customer."
        assert t.run(order_id="A9999") == "Error: no order A9999 for this customer."


@pytest.mark.parametrize("days, start", [(0, "allowed"), (30, "allowed"), (31, "not allowed")])
def test_refund_limit(days, start):
    order = {"status": "delivered", "delivered_days_ago": days, "price": "10.00"}
    assert tools.refund_decision(order).startswith(start + ":")


def test_no_refund_before_delivery():
    _, check_refund = order_tools("carla@example.com")
    assert check_refund.run(order_id="A1003").startswith("not allowed: the order has not been")


def test_sample_refunds():
    assert order_tools(ANNA)[1].run(order_id="A1001") == "allowed: full refund of $89.00, day 5 of 30"
    assert order_tools("ben@example.com")[1].run(order_id="A1002").startswith("not allowed: delivered 45")


def test_articles():
    list_articles, read_article = tools.make_product_tools([])
    assert len(list_articles.run().splitlines()) == 5
    assert "stove-wont-light: Camping stove won't light" in list_articles.run()
    assert "gas valve" in read_article.run(name="stove-wont-light")


@pytest.mark.parametrize("name", ["../orders.json", "../orders", "/etc/passwd", "", "stove-wont-light.md"])
def test_only_articles_can_be_read(name):
    _, read_article = tools.make_product_tools([])
    assert read_article.run(name=name).startswith("Error: no article")


def test_every_call_is_logged():
    log = []
    order_tools(ANNA, log)[0].run(order_id="a1001")
    assert log == [{"agent": "order", "tool": "get_order", "input": "A1001",
                    "result": "Trail backpack, $89.00, delivered 5 days ago"}]
