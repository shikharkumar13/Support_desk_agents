import os
import subprocess
import sys
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app import desk, main, tracing

LOGIN = ("support", "test-password")
TICKET = {"email": "anna@example.com", "message": "Where is my secret order?"}
RESULT = {"status": "draft_ready", "reason": "", "topics": ["order"], "draft": "Hi", "refund": "no",
          "facts": [], "tools": ["get_order"], "steps": []}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(main, "daily_limit", main.DailyLimit())
    monkeypatch.setattr(desk, "handle_ticket", lambda email, message: RESULT)
    return TestClient(main.app)


def test_health_needs_no_password(client):
    reply = client.get("/health")
    assert (reply.status_code, reply.text) == (200, "ok")


@pytest.mark.parametrize("login", [None, ("support", "wrong"), ("wrong", "test-password"), ("support", "")])
def test_password_is_needed(client, login):
    for path in ["/", "/docs", "/openapi.json"]:
        assert client.get(path, auth=login).status_code == 401
    assert client.post("/api/tickets", json=TICKET, auth=login).status_code == 401


def test_page_and_docs(client):
    assert "Customer Support Desk" in client.get("/", auth=LOGIN).text
    assert client.get("/docs", auth=LOGIN).status_code == 200
    assert "/api/tickets" in client.get("/openapi.json", auth=LOGIN).json()["paths"]


def test_a_ticket(client):
    reply = client.post("/api/tickets", json=TICKET, auth=LOGIN)
    assert (reply.status_code, reply.json()) == (200, RESULT)


@pytest.mark.parametrize("change", [{"message": "x" * 2001}, {"message": "  "}, {"email": "secret"}, {"email": None}])
def test_invalid_input(client, change):
    reply = client.post("/api/tickets", json={**TICKET, **change}, auth=LOGIN)
    assert reply.status_code == 422
    assert "2,000" in reply.json()["detail"] and "secret" not in reply.text


def test_longest_message_is_accepted(client):
    assert client.post("/api/tickets", json={**TICKET, "message": "é" * 2000}, auth=LOGIN).status_code == 200


def test_huge_request(client):
    assert client.post("/api/tickets", json={**TICKET, "message": "x" * 30_000}, auth=LOGIN).status_code == 413


def test_daily_limit(client):
    for _ in range(main.DAILY_LIMIT):
        assert client.post("/api/tickets", json=TICKET, auth=LOGIN).status_code == 200
    reply = client.post("/api/tickets", json=TICKET, auth=LOGIN)
    assert reply.status_code == 429 and "daily limit" in reply.json()["detail"]
    main.daily_limit.day = date(2020, 1, 1)  # a new day starts
    assert client.post("/api/tickets", json=TICKET, auth=LOGIN).status_code == 200


def test_errors_are_plain_and_private(client, monkeypatch, caplog):
    def broken(email, message):
        try:
            raise TimeoutError(message)
        except TimeoutError as e:
            raise RuntimeError(f"key sk-123 failed for {email}: {message}") from e
    monkeypatch.setattr(desk, "handle_ticket", broken)
    reply = client.post("/api/tickets", json=TICKET, auth=LOGIN)
    assert reply.status_code == 503
    for secret in ["sk-123", "anna@", "secret order"]:
        assert secret not in reply.text and secret not in caplog.text
    assert "RuntimeError < TimeoutError" in caplog.text


def test_other_libraries_stay_out_of_the_log():
    code = ("import logging, app.main; logging.getLogger('crewai.x').error('secret order'); "
            "logging.error('secret order'); app.main.log.info('our line')")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert "our line" in done.stderr and "secret order" not in done.stderr + done.stdout


def test_log_has_no_message_or_email(client, caplog):
    client.post("/api/tickets", json=TICKET, auth=LOGIN)
    assert "tools=get_order" in caplog.text
    assert "anna@" not in caplog.text and "secret order" not in caplog.text


def test_no_password_no_start():
    done = subprocess.run([sys.executable, "-c", "import app.main"], capture_output=True, text=True,
                          env={**os.environ, "APP_PASSWORD": ""})
    assert done.returncode != 0 and "APP_PASSWORD is not set" in done.stderr


def test_the_web_app_turns_on_tracing():
    code = "import app.main; from app import tracing; print(bool(tracing.client))"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          env={**os.environ, "LANGFUSE_PUBLIC_KEY": "pk-test", "LANGFUSE_SECRET_KEY": "sk-test",
                               "LANGFUSE_BASE_URL": "http://127.0.0.1:9"})
    assert done.stdout.strip() == "True"


def test_waiting_traces_are_sent_when_the_app_stops(monkeypatch):
    sent = []
    monkeypatch.setattr(tracing, "finish", lambda: sent.append(True))
    with TestClient(main.app):
        assert sent == []
    assert sent == [True]
