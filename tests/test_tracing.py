"""What really leaves the app. A small local server plays both OpenAI and Langfuse."""

import gzip
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

import evaluate
from app import desk, tracing

IMAGE = "data:image/png;base64,U0VDUkVUTVNH"  # Langfuse uploads embedded images separately
MESSAGE = f"SECRETMSG the stove from A1004 won't light {IMAGE}"
EMAIL = "secretmail@example.com"
SECRETS = [b"SECRETMSG", b"U0VDUkVUTVNH", b"secretmail", b"A1004"]


def model_answer(body):
    tools = [t["function"]["name"] for t in body.get("tools", [])]
    if "get_order" in tools and not any(m["role"] == "tool" for m in body["messages"]):
        call = {"name": "get_order", "arguments": '{"order_id": "A1004"}'}
        return {"role": "assistant", "content": None,
                "tool_calls": [{"id": "c1", "type": "function", "function": call}]}
    if tools:
        answer = {"facts": ["SECRETMSG fact"]}
    elif "needs_human" in json.dumps(body):
        answer = {"topics": ["order"], "order_ids": ["A1004"], "needs_human": False, "reason": ""}
    else:  # $999.00 is in no tool result, so the writer is asked to try again
        answer = {"reply": "SECRETMSG costs $999.00", "refund": "not_discussed"}
    return {"role": "assistant", "content": json.dumps(answer)}


class FakeServer(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.answer(404, {})

    def do_POST(self):
        body = self.rfile.read(int(self.headers["content-length"]))
        if not self.path.startswith("/v1/"):
            if self.headers.get("content-encoding") == "gzip":
                body = gzip.decompress(body)
            self.server.sent.append((self.path, body))
            return self.answer(200, {})
        if self.server.model_fails:
            return self.answer(400, {"error": {"message": f"bad request: {MESSAGE}", "type": "invalid"}})
        message = model_answer(json.loads(body))
        self.answer(200, {"id": "x", "object": "chat.completion", "created": 1, "model": "gpt-6-luna",
                          "choices": [{"index": 0, "message": message,
                                       "finish_reason": "tool_calls" if "tool_calls" in message else "stop"}],
                          "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}})

    def answer(self, code, content):
        data = json.dumps(content).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def server(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeServer)
    server.sent, server.model_fails = [], False
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("OPENAI_BASE_URL", f"{address}/v1")
    monkeypatch.setenv("OPENAI_API_BASE", f"{address}/v1")
    monkeypatch.setenv("OPENAI_MODEL", "openai/gpt-6-luna")
    monkeypatch.setenv("LANGFUSE_BASE_URL", address)
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", f"pk-{uuid.uuid4()}")  # Langfuse keeps one client per key
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test")
    yield server
    if tracing.client:
        from openinference.instrumentation.crewai import CrewAIInstrumentor
        from openinference.instrumentation.openai import OpenAIInstrumentor
        CrewAIInstrumentor().uninstrument()
        OpenAIInstrumentor().uninstrument()
        tracing.client.shutdown()
        tracing.client, tracing.full_text = None, False
    server.shutdown()


def spans_in(sent):
    return [span for path, body in sent if path.endswith("/v1/traces")
            for resource in ExportTraceServiceRequest.FromString(body).resource_spans
            for scope in resource.scope_spans for span in scope.spans]


def attributes(span):
    return {a.key: a.value for a in span.attributes}


def labels_in(sent):
    """The live/evaluation label of every batch of spans."""
    return {attributes(resource.resource)["langfuse.environment"].string_value
            for path, body in sent if path.endswith("/v1/traces")
            for resource in ExportTraceServiceRequest.FromString(body).resource_spans}


def test_live_traces_hold_details_but_no_text(server):
    tracing.start()
    assert desk.handle_ticket(EMAIL, MESSAGE)["status"] == "needs_human"
    tracing.finish()
    everything = b"".join(path.encode() + body for path, body in server.sent)
    assert [s for s in SECRETS if s in everything] == []

    spans = spans_in(server.sent)
    names = [s.name for s in spans]
    assert len({s.trace_id for s in spans}) == 1
    assert names.count("ticket") == 1 and names.count("get_order.run") == 1 and "step" not in names
    assert names.count("Support Reply Writer._execute_core") == 2
    ticket = attributes(next(s for s in spans if s.name == "ticket"))
    assert "needs_human" in ticket["langfuse.observation.metadata.status"].string_value
    assert "get_order" in str(ticket["langfuse.observation.metadata.tools"])
    assert "langfuse.observation.metadata.writer_retried" in ticket
    assert labels_in(server.sent) == {"live"}
    calls = [attributes(s) for s in spans if s.name == "ChatCompletion"]
    assert calls and all(c["llm.token_count.total"].int_value == 120 for c in calls)


def test_a_failed_model_call_leaves_only_the_kind_of_error(server):
    server.model_fails = True
    tracing.start()
    with pytest.raises(Exception):
        desk.handle_ticket(EMAIL, MESSAGE)
    tracing.finish()
    everything = b"".join(path.encode() + body for path, body in server.sent)
    assert [s for s in SECRETS if s in everything] == []
    ticket = attributes(next(s for s in spans_in(server.sent) if s.name == "ticket"))
    assert "BadRequestError 400" in ticket["langfuse.observation.metadata.error"].string_value


def test_evaluation_sends_the_text_and_a_score(server):
    tracing.start(with_text=True)
    sample = {"id": 1, "name": "stove", "email": EMAIL, "message": MESSAGE,
              "expect": {"status": "draft_ready", "topics": ["order"]}}
    mistakes, _ = evaluate.run_once(sample, triage_only=False)
    tracing.finish()
    assert mistakes == ["status is needs_human, expected draft_ready"]
    spans = spans_in(server.sent)
    assert b"SECRETMSG" in b"".join(s.SerializeToString() for s in spans)
    assert {"evaluation", "ticket"} <= {s.name for s in spans}
    assert labels_in(server.sent) == {"evaluation"}
    scores = b"".join(body for path, body in server.sent if not path.endswith("/v1/traces"))
    assert b'"passed"' in scores and b"expected draft_ready" in scores


def test_no_keys_no_tracing(server, monkeypatch):
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "")
    tracing.start()
    assert tracing.client is None
    assert desk.handle_ticket(EMAIL, MESSAGE)["status"] == "needs_human"
    assert server.sent == []


def test_langfuse_down_does_not_matter(server, monkeypatch, caplog):
    monkeypatch.setenv("LANGFUSE_BASE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("LANGFUSE_TIMEOUT", "1")
    tracing.start()
    assert desk.handle_ticket(EMAIL, MESSAGE)["status"] == "needs_human"
    tracing.finish()
    ours = [r.getMessage() for r in caplog.records if r.name == "support_desk"]
    assert any("Langfuse could not be reached" in line for line in ours)
    assert not any(s.decode() in line for s in SECRETS for line in ours)


def test_a_broken_setup_does_not_matter(server, monkeypatch, caplog):
    import langfuse

    def broken(**settings):
        raise ValueError("SECRETMSG")
    monkeypatch.setattr(langfuse, "Langfuse", broken)
    tracing.start()
    assert tracing.client is None
    assert "tracing is off: ValueError" in caplog.text and "SECRETMSG" not in caplog.text


def test_known_steps_keep_their_name_and_others_lose_it():
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    received, provider = InMemorySpanExporter(), tracing.FilteredProvider()
    provider.add_span_processor(SimpleSpanProcessor(received))
    for name in ["InputTokenCountResponse", "SECRETMSG"]:  # the first is CrewAI counting tokens
        provider.get_tracer("test").start_span(name).end()
    assert [s.name for s in received.get_finished_spans()] == ["InputTokenCountResponse", "step"]
