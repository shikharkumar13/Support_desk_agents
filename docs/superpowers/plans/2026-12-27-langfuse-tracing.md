# Langfuse Tracing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Trace every ticket in Langfuse, with details only for the live app and full text plus scores for `evaluate.py`.

**Architecture:** `app/tracing.py` owns everything about tracing. OpenInference records the CrewAI and OpenAI calls, and in the live app a filter in front of Langfuse's span processor passes on only listed names and attributes.

**Tech Stack:** Python 3.12, CrewAI 1.15.54, Langfuse 5.3.0, OpenInference, OpenTelemetry, pytest.

**Spec:** `docs/superpowers/specs/2026-12-27-langfuse-tracing-design.md`

## Global Constraints

- Exact versions: `langfuse==5.3.0`, `openinference-instrumentation-crewai==1.1.34`, `openinference-instrumentation-openai==0.1.81`.
- Tracing is off unless both `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are set.
- Only `evaluate.py` may call `tracing.start(with_text=True)`. No environment variable may turn on full text.
- A live trace never holds the message, email, order numbers, prompts, facts, drafts, tool inputs or results, or error text.
- A tracing problem never fails a ticket.
- Work on the branch `add-langfuse-tracing`. Commands assume `source .venv/bin/activate`.

---

### Task 1: Tracing with the live filter

**Files:**
- Create: `app/tracing.py`, `tests/test_tracing.py`
- Modify: `requirements.txt`, `tests/conftest.py`, `app/desk.py`

**Interfaces:**
- Produces: `tracing.start(with_text=False)`, `tracing.finish()`, `tracing.step(name)` (a context manager giving a `Step`), `Step.note(**details)`, `Step.text(**texts)`, `Step.score(passed, comment="")`, `tracing.error_kinds(error) -> str`, and the module values `tracing.client` and `tracing.full_text`.
- `desk.handle_ticket(email, message)` keeps its signature and result.

- [ ] **Step 1: Add the packages**

Append to `requirements.txt`, then run `pip install -r requirements.txt`:

```text
langfuse==5.3.0  # sends traces to Langfuse
openinference-instrumentation-crewai==1.1.34  # records what the agents and tools do
openinference-instrumentation-openai==0.1.81  # records model calls and tokens
```

- [ ] **Step 2: Keep the tests away from the real Langfuse**

Append to `tests/conftest.py`. `load_dotenv()` doesn't replace a variable that is already set, even to an empty value.

```python
os.environ["LANGFUSE_PUBLIC_KEY"] = ""  # tests never send traces to the real Langfuse
os.environ["LANGFUSE_SECRET_KEY"] = ""
```

- [ ] **Step 3: Write the failing tests**

Create `tests/test_tracing.py`:

```python
"""What really leaves the app. A small local server plays both OpenAI and Langfuse."""

import gzip
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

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
```

- [ ] **Step 4: Check that they fail**

Run: `pytest tests/test_tracing.py -q`
Expected: an import error, because `app.tracing` does not exist

- [ ] **Step 5: Create `app/tracing.py`**

```python
"""
Sends traces to Langfuse, so you can see what each agent did, how long it took and what it cost.

Off unless LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY are set. Unless start(full_text=True) is
called, which only evaluate.py does, no customer text leaves the app: a span may keep only
the names and attributes listed here, and everything else is dropped.
"""

import logging
import os
import re
from contextlib import contextmanager

from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor, TracerProvider
from opentelemetry.trace import Status

log = logging.getLogger("support_desk")

SAFE_NAME = re.compile(r"ticket|ChatCompletion|(Support Triage Agent|Order Specialist|Product Specialist|"
                       r"Support Reply Writer)\._execute_core|"
                       r"(get_order|check_refund|list_articles|read_article)\.run")
SAFE_ATTRIBUTES = re.compile(
    r"openinference\.span\.kind|llm\.(model_name|system|provider)|llm\.token_count\..+|"
    r"langfuse\.(environment|trace\.name|observation\.type|internal\..+)|"
    r"langfuse\.observation\.metadata\.(status|topics|tools|writer_retried|error)")

client = None       # the Langfuse client, or None while tracing is off
full_text = False


def error_kinds(error):
    """Name an error and what caused it, without its text: 'RuntimeError < AuthenticationError 401'."""
    kinds = []
    while error and len(kinds) < 6:
        kinds.append(f"{type(error).__name__} {getattr(error, 'status_code', '')}".strip())
        error = error.__cause__ or error.__context__
    return " < ".join(kinds)


# ---------------------------------------------------------------- The live filter

def without_text(span):
    """Copy a finished span, keeping only what is on the lists above."""
    name = "crew" if span.name.startswith("Crew_") else span.name
    errors = [str(e.attributes.get("exception.type")) for e in span.events if e.name == "exception"]
    return ReadableSpan(
        name=name if name == "crew" or SAFE_NAME.fullmatch(name) else "step",
        context=span.context, parent=span.parent, resource=span.resource, kind=span.kind,
        attributes={k: v for k, v in span.attributes.items() if SAFE_ATTRIBUTES.fullmatch(k)},
        status=Status(span.status.status_code, ", ".join(errors) or None),
        start_time=span.start_time, end_time=span.end_time,
        instrumentation_scope=span.instrumentation_scope)


class FilterFirst(SpanProcessor):
    """Hands Langfuse the filtered copy, so nothing in Langfuse ever sees the original."""

    def __init__(self, inner):
        self.inner = inner

    def on_start(self, span, parent_context=None):
        self.inner.on_start(span, parent_context)

    def on_end(self, span):
        self.inner.on_end(without_text(span))

    def shutdown(self):
        self.inner.shutdown()

    def force_flush(self, timeout_millis=30000):
        return self.inner.force_flush(timeout_millis)


class FilteredProvider(TracerProvider):
    def add_span_processor(self, processor):
        super().add_span_processor(FilterFirst(processor))


class SendingFailed(logging.Handler):
    """Replaces the sender's own error, which could quote what it was sending."""

    def emit(self, record):
        log.warning("tracing: Langfuse could not be reached or refused the traces")


# ---------------------------------------------------------------- Start and stop

def start(with_text=False):
    """Turn tracing on if the keys are set. A problem here is logged and never raised."""
    global client, full_text
    public_key, secret_key = os.getenv("LANGFUSE_PUBLIC_KEY"), os.getenv("LANGFUSE_SECRET_KEY")
    if client or not (public_key and secret_key):
        return
    try:
        from langfuse import Langfuse
        from openinference.instrumentation.crewai import CrewAIInstrumentor
        from openinference.instrumentation.openai import OpenAIInstrumentor

        sender = logging.getLogger("opentelemetry.exporter.otlp.proto.http.trace_exporter")
        sender.handlers, sender.propagate = [SendingFailed(logging.ERROR)], False
        label = "evaluation" if with_text else "live"
        # The label goes on the resource as well, because the libraries' own spans don't get it
        resource = Resource.create({"langfuse.environment": label})
        provider = (TracerProvider if with_text else FilteredProvider)(resource=resource)
        new_client = Langfuse(public_key=public_key, secret_key=secret_key, tracer_provider=provider,
                              environment=label)
        CrewAIInstrumentor().instrument(tracer_provider=provider)
        OpenAIInstrumentor().instrument(tracer_provider=provider)
        client, full_text = new_client, with_text
    except Exception as e:
        log.warning("tracing is off: %s", error_kinds(e))


def finish():
    """Send what is still waiting. Call it before a short program ends."""
    if client:
        try:
            client.flush()
        except Exception as e:
            log.warning("tracing: %s", error_kinds(e))


# ---------------------------------------------------------------- Used by the desk

class Step:
    """One span. Does nothing while tracing is off, and never raises."""

    def __init__(self, span=None):
        self.span = span

    def _try(self, action):
        if self.span:
            try:
                action()
            except Exception as e:
                log.warning("tracing: %s", error_kinds(e))

    def note(self, **details):
        """Add details that hold no customer text. New names must also go in SAFE_ATTRIBUTES."""
        self._try(lambda: self.span.update(metadata=details))

    def text(self, **texts):
        """Add input= or output=. Ignored unless full text is on."""
        if full_text:
            self._try(lambda: self.span.update(**texts))

    def score(self, passed, comment=""):
        """Mark the whole trace as passed or failed. Ignored unless full text is on."""
        if full_text:
            self._try(lambda: self.span.score_trace(name="passed", value=int(passed), data_type="BOOLEAN",
                                                    comment=comment or None))


@contextmanager
def step(name):
    """Everything the agents do inside this block belongs to one step."""
    try:
        opened = client.start_as_current_observation(name=name) if client else None
        current = Step(opened.__enter__() if opened else None)
    except Exception as e:
        log.warning("tracing: %s", error_kinds(e))
        opened, current = None, Step()
    try:
        yield current
    except Exception as e:
        current.note(error=error_kinds(e))
        raise
    finally:
        if opened:
            try:
                opened.__exit__(None, None, None)
            except Exception as e:
                log.warning("tracing: %s", error_kinds(e))
```

- [ ] **Step 6: Trace each ticket in `app/desk.py`**

Change the import to `from app import agents, tracing`. Replace the first two lines of `handle_ticket` with this, leaving the rest of the old body under `run_agents`:

```python
def handle_ticket(email, message):
    """Run the agents and return the result. Raises an exception if the AI can't be reached."""
    with tracing.step("ticket") as step:
        step.text(input={"email": email, "message": message})
        result = run_agents(email, message, step)
        step.note(status=result["status"], topics=result["topics"], tools=result["tools"])
        step.text(output=result)
        return result


def run_agents(email, message, step):
```

Mark a retry, as the first line inside the first `if problems:` (the one inside the `try`):

```python
            step.note(writer_retried=True)
```

In the `__main__` block, replace the `outcome = ...` line with:

```python
    tracing.start()
    outcome = handle_ticket(sys.argv[1], sys.argv[2])
    tracing.finish()
```

- [ ] **Step 7: Check that everything passes**

Run: `pytest -q`
Expected: 66 passed

- [ ] **Step 8: Prove that the privacy tests can fail**

In `FilterFirst.on_end`, temporarily change `without_text(span)` to `span`.

Run: `pytest tests/test_tracing.py -q`
Expected: `test_live_traces_hold_details_but_no_text` and `test_a_failed_model_call_leaves_only_the_kind_of_error` fail

Put `without_text(span)` back and run `pytest -q` again. Expected: 66 passed.

- [ ] **Step 9: Commit**

```bash
git add app/tracing.py app/desk.py requirements.txt tests/conftest.py tests/test_tracing.py
git commit -m "Trace tickets in Langfuse without customer text"
```

### Task 2: Turn it on in the web app

**Files:**
- Modify: `app/main.py`
- Test: `tests/test_web.py`

**Interfaces:**
- Consumes: `tracing.start()`, `tracing.error_kinds(error)`, `tracing.client`, `tracing.full_text`.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_web.py`:

```python
def test_the_web_app_traces_without_text():
    code = "import app.main; from app import tracing; print(bool(tracing.client), tracing.full_text)"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          env={**os.environ, "LANGFUSE_PUBLIC_KEY": "pk-test", "LANGFUSE_SECRET_KEY": "sk-test",
                               "LANGFUSE_BASE_URL": "http://127.0.0.1:9"})
    assert done.stdout.strip() == "True False"
```

- [ ] **Step 2: Check that it fails**

Run: `pytest tests/test_web.py -q`
Expected: 1 failed: the output is `False False`

- [ ] **Step 3: Change `app/main.py`**

Replace `from app import desk` with:

```python
from app import desk, tracing
from app.tracing import error_kinds
```

Delete the whole `error_kinds` function, which now lives in `app/tracing.py`. In its place, after `logging.basicConfig(...)`, add:

```python
tracing.start()  # does nothing without the Langfuse keys
```

- [ ] **Step 4: Check that everything passes**

Run: `pytest -q`
Expected: 67 passed

- [ ] **Step 5: Commit**

```bash
git add app/main.py tests/test_web.py
git commit -m "Turn on tracing in the web app"
```

### Task 3: Full text and scores from evaluate.py

**Files:**
- Modify: `evaluate.py`
- Test: `tests/test_tracing.py`

**Interfaces:**
- Consumes: `tracing.start(with_text=True)`, `tracing.finish()`, `tracing.step(name)`, `Step.note`, `Step.score`.
- `run_once(sample, triage_only)` still returns `(mistakes, details)`.

- [ ] **Step 1: Write the failing test**

In `tests/test_tracing.py`, add `import evaluate` on the line above `from app import desk, tracing`. Add this test:

```python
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
```

- [ ] **Step 2: Check that it fails**

Run: `pytest tests/test_tracing.py -q`
Expected: 1 failed: there is no `evaluation` span

- [ ] **Step 3: Change `evaluate.py`**

Change the import to `from app import agents, desk, tracing`. Replace the first two lines of `run_once` with this, leaving the old `try` block under `answer_once`:

```python
def run_once(sample, triage_only):
    """Return (mistakes, details), and record them in Langfuse if tracing is on."""
    with tracing.step("evaluation") as step:
        step.note(sample=f"{sample['id']} {sample['name']}")
        mistakes, details = answer_once(sample, triage_only)
        step.score(not mistakes, "; ".join(mistakes))
        return mistakes, details


def answer_once(sample, triage_only):
```

In `main()`, add this above `started = time.time()`:

```python
    tracing.start(with_text=True)  # the samples are made up, so the full text may be sent
```

Add this as the last line of `main()`, after the score is printed:

```python
    tracing.finish()
```

- [ ] **Step 4: Check that everything passes**

Run: `pytest -q`
Expected: 68 passed

- [ ] **Step 5: Commit**

```bash
git add evaluate.py tests/test_tracing.py
git commit -m "Send evaluation runs and scores to Langfuse"
```

### Task 4: Instructions

**Files:**
- Modify: `.env.example`, `README.md`

- [ ] **Step 1: Append to `.env.example`**

```text
# optional: send traces to Langfuse. Leave the keys out to turn tracing off
# LANGFUSE_PUBLIC_KEY=pk-lf-...
# LANGFUSE_SECRET_KEY=sk-lf-...
# LANGFUSE_BASE_URL=https://cloud.langfuse.com
# (for the US region: https://us.cloud.langfuse.com)
```

- [ ] **Step 2: Update `README.md`**

Add this row to the file table under "How it works", after `app/checks.py`:

```markdown
| `app/tracing.py` | Sends traces to Langfuse, and keeps customer text out of them |
```

Add this section before "## Change it":

```markdown
## See what the agents did

Tracing with [Langfuse](https://langfuse.com) is optional, and off until you add keys.

1. Create a Langfuse project in the EU or US region and make a pair of API keys.
2. Put `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL` in `.env`.
3. Run `python evaluate.py --only 1 --runs 1` and open the trace in Langfuse.

| Where it runs | Label | What is sent |
|---|---|---|
| Web app, `python -m app.desk` | `live` | Agent and tool names, times, tokens, topics, status, kind of error |
| `evaluate.py` | `evaluation` | All of that, plus the full text and a pass or fail score |

The live app never sends Langfuse the message, email address, order number or draft. To record a new detail, add its name to `SAFE_ATTRIBUTES` in `app/tracing.py`. Keep real customer messages out of `sample_messages.json`, because `evaluate.py` sends their full text.
```

In "Put it online with Render", add to the end of step 4:

```markdown
To trace the live app, also add `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL`.
```

- [ ] **Step 3: Commit**

```bash
git add .env.example README.md
git commit -m "Explain how to turn on tracing"
```

### Task 5: Check it against the real Langfuse

This needs the owner's Langfuse keys in `.env`, and uses a little OpenAI credit. Nothing before this task has talked to the real Langfuse.

- [ ] **Step 1: Full text.** Run `python evaluate.py --only 1 --runs 1`. In Langfuse, filter on the environment `evaluation`. Expect one trace with the text, tokens, a cost and a `passed` score. If the cost is empty, add a price for the model in Langfuse's model settings.
- [ ] **Step 2: Details only.** Run `python -m app.desk dev@example.com "The stove from A1004 won't light."` Filter on `live`. Expect one trace with times and tokens. Open every step and confirm there is no message, email, order number or draft.
- [ ] **Step 3: Units.** Note how many units the two runs used, and correct the estimate in the spec if it is wrong.
- [ ] **Step 4: Memory.** Build and run the Docker image, send three messages at once, and read the peak from `docker stats`. Update the "190 MB" figure in `README.md` and check that it fits the Render plan.
- [ ] **Step 5: Go live.** After the owner approves the merge, they add the three variables in Render. Send one message and repeat the check from Step 2.
