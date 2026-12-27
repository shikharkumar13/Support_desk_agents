# Customer Support Desk (multi-agent pattern)

Paste in a customer's message and get back a draft reply, plus the facts it is based on. A person reads the draft and decides whether to send it. The app never sends anything and never refunds anyone.

Four AI agents share the work, and each one has only the tools it needs. The orders and help articles are made up. Messages are sent to OpenAI, so use only made-up data.

## Run it

You need Python 3.12 and an OpenAI API key.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # then fill in your OpenAI key and choose a password
uvicorn app.main:app --reload
```

Open http://localhost:8000 and log in with `APP_USERNAME` and `APP_PASSWORD` from `.env`. The API description is at `/docs`.

Or handle one message in the terminal:

```bash
python -m app.desk dev@example.com "The stove from A1004 won't light. If I can't fix it, can I return it?"
```

```
[triage] topics: order, product | order: A1004 | needs a person: no
[order] get_order("A1004") -> Camping stove, $64.00, delivered 10 days ago
[order] check_refund("A1004") -> allowed: full refund of $64.00, day 10 of 30
[product] list_articles() -> delivery-times: Delivery times ...
[product] read_article("stove-wont-light") -> # Camping stove won't light ...
[writer] draft written
[check] passed

Status: draft_ready
```

## How it works

```
message ──► Triage ──► Order agent and/or Product agent ──► Writer ──► Python checks ──► draft
              │                                               ▲             │
              └──► needs a person                             └── problems? ┴─ once, then a person
```

| File | What it does |
|---|---|
| `app/desk.py` | Runs the agents in order |
| `app/agents.py` | Runs one agent and reads its JSON answer |
| `app/prompts.py` | Every role and task, as plain text |
| `app/tools.py` | The four tools, and the refund rule |
| `app/checks.py` | Compares the draft with what the tools really returned |
| `app/tracing.py` | Sends traces to Langfuse, and keeps customer text out of them |
| `app/main.py`, `app/page.html` | The web app, its password and its limits |

- **Python decides refunds.** The agents only pass the answer on.
- **The model can't choose whose orders it sees.** The customer's email is fixed inside the order tools. Someone else's order looks the same as one that doesn't exist.
- **The email address is not proof of who someone is.** Anyone with the password can type any address. A real system would take it from a verified login.
- **The checks can't judge tone** or tell whether the reply answers the question. That is why a person reads every draft.

## Test it

```bash
pytest                          # no AI, no key, a few seconds
python evaluate.py              # the real model: 20 messages, 3 times each, under a minute
python evaluate.py --only 6 8   # just these messages
python evaluate.py --triage     # only the first agent
```

`evaluate.py` uses your OpenAI credit. Run it after every prompt change. The last run scored 60/60.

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

## Change it

- **Orders:** `data/orders.json`. Deliveries are stored as "days ago", so the sample answers stay right.
- **Refund limit:** `data/policy.json`
- **Help articles:** add `.md` files to `data/articles/`. The first line is the title.
- **Model:** set `OPENAI_MODEL`

## Run it with Docker

```bash
docker build -t support-desk .
docker run --rm --env-file .env -p 8000:8000 support-desk
```

It peaked at about 190 MB of memory with three messages at once.

## Put it online with Render

The app is live at https://support-desk-agents-67cq.onrender.com (password needed). These are the steps to set it up again.

1. At OpenAI, make a separate project and key for this app. Set a monthly limit and turn on **Enforce a hard limit**. A message uses about 2,200 input and 340 output tokens on average.
2. Push this folder to a private GitHub repository.
3. In [Render](https://render.com), create a **Web Service** from the repository. Choose **Docker** as the language and pick a plan.
4. Add `OPENAI_API_KEY`, `OPENAI_MODEL`, `APP_USERNAME` and a long random `APP_PASSWORD` as environment variables. `OPENAI_MODEL` is `openai/gpt-6-luna` unless you want another model. To trace the live app, also add `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL`.
5. Set the health check path to `/health` and auto-deploy to **After CI Checks Pass**.
6. Open the address. Check that it asks for the password, then send messages 1, 4 and 7 from `sample_messages.json`.

To undo a bad release, use Render's rollback, or revert the commit and push.

## Limits

| Limit | Value | Where |
|---|---|---|
| Message length | 2,000 characters | `app/main.py` |
| Messages a day, everyone together | 50, counted in memory, so a restart resets it | `app/main.py` |
| Rounds and time for one agent | 8 rounds, 90 seconds | `app/agents.py` |

The log records the topics, tool names and time taken, never the message or the email address.
