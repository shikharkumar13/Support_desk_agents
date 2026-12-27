# Langfuse tracing: design

Approved 2026-12-27.

> **Changed later on 2026-12-27:** the owner chose to send the full text everywhere, including Render, because details-only traces showed no input or output for messages typed into the web app. The live filter was removed. Everything below about "details only" and the filter describes the first version, which is in the git history (`91fcac0`). The rest still applies.

## Goal

See what each agent did on a ticket, how long it took and what it cost, and compare prompt changes, without customer text leaving the live app for Langfuse.

## Decisions

- **Tool:** Langfuse. It has a CrewAI setup, is built on OpenTelemetry and can be self-hosted later.
- **Privacy:** `evaluate.py` sends full text, because its samples are made up. The web app and `python -m app.desk` send details only.
- **Off by default:** nothing is traced unless `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are both set. The tests set both to empty, so they never reach the real Langfuse.
- **Full text is chosen in code, not by a setting,** so a wrong setting on Render can't expose messages.

## What a live trace holds

One trace per ticket, labelled `live`:

- names of the agents and tools, start and end times
- model, provider and token counts
- status, topics, tools used, and whether the writer had to try again
- for errors, only the kind, such as `BadRequestError 400`

It never holds the message, email address, order numbers, prompts, facts, draft, tool inputs or results, or error text.

## How the filter works

The library's own "hide" settings are not enough. In a test, the message still got out through CrewAI's `crew_tasks` attribute and through error text. Langfuse's masking hook is not enough either: it runs after the step that uploads embedded images.

So `app/tracing.py` wraps the Langfuse span processor. When a span ends, Langfuse gets a new copy holding only allowed names and attributes. Events and links are dropped. An unknown attribute is dropped, and an unknown span name becomes `step`, so a library update can't add a leak.

## Parts

| File | Change |
|---|---|
| `app/tracing.py` (new) | `start()`, `finish()`, `step()`, the filter and `error_kinds()` |
| `app/desk.py` | One `ticket` step around each ticket. The CLI starts and finishes tracing |
| `app/main.py` | Starts tracing. `error_kinds()` moves to `app/tracing.py` |
| `evaluate.py` | One `evaluation` step around each run, labelled `evaluation`, with a `passed` score and the mistakes |
| `requirements.txt`, `.env.example`, `README.md`, `tests/` | Packages, keys, instructions and tests |

## When Langfuse fails

Traces are sent in the background. Setup and sending problems are logged as one line of our own, without customer text, and never fail a ticket.

## Tests

A local server plays both OpenAI and Langfuse, and the tests search the bytes really sent. They cover: no text in a live trace, including an embedded image and a failed model call; text and a score from `evaluate.py`; no keys; Langfuse down; a broken setup.

## Cost and limits

- A real one-topic ticket made 22 observations, so about 23 Langfuse units with the trace itself. At 50 such tickets a day that is about 34,500 a month. The free plan has 50,000. Tickets with both topics and `evaluate.py` runs use more. Six of the 22 are CrewAI counting tokens.
- Starting the app took about 200 MB of memory with tracing on and 170 MB with it off, measured on a Mac. Check it on Render.

## Not included

Alerts, dashboards, prompt management in Langfuse, user feedback scores and self-hosting.
