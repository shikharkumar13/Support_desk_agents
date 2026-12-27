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

SAFE_NAME = re.compile(r"ticket|ChatCompletion|InputTokenCountResponse|"
                       r"(Support Triage Agent|Order Specialist|Product Specialist|"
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
