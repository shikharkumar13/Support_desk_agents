# Customer Support Desk (multi-agent pattern)

Paste in a customer's message and get back a draft reply, plus the facts it is based on. A person reads the draft and decides whether to send it. The app never sends anything and never refunds anyone.

Four AI agents share the work, and each one has only the tools it needs. The orders and help articles are made up. Messages are sent to OpenAI, and to [Langfuse](#trace-it-with-langfuse) if you turn on tracing, so use only made-up data.

## Run it

You need Python 3.12 and an OpenAI API key. Langfuse keys are optional.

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
| `app/tracing.py` | Sends traces to Langfuse, if the keys are set |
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

## Trace it with Langfuse

[Langfuse](https://langfuse.com) shows what each agent read and wrote, how long it took and what it cost. It is optional, and off until both keys are set.

1. Sign up at Langfuse and choose the EU or US region. Create a project, then create API keys in its settings.
2. Add these lines to `.env`, without quotes. The address must match your region.

   ```
   LANGFUSE_PUBLIC_KEY=pk-lf-...
   LANGFUSE_SECRET_KEY=sk-lf-...
   LANGFUSE_BASE_URL=https://us.cloud.langfuse.com
   ```

   For the EU region, use `https://cloud.langfuse.com`.
3. If the web app is running, stop it and start it again, so it reads the keys.
4. Make one trace of each kind. This uses a little OpenAI credit.

   ```bash
   python evaluate.py --only 1 --runs 1
   python -m app.desk dev@example.com "The stove from A1004 won't light."
   ```
5. In Langfuse, open the project's traces and filter by environment: `evaluation` for the first, `live` for the second. Click the `ticket` step to see the message under **Input** and the draft under **Output**. A trace can take a minute to arrive in full.

To turn tracing off, remove the keys and restart.

| Where it runs | Environment | What is sent |
|---|---|---|
| Web app, `python -m app.desk` | `live` | The full text, times, tokens, cost, topics, status and errors |
| `evaluate.py` | `evaluation` | All of that, plus a pass or fail score |

**Langfuse stores everything typed into the app:** the email address, the message, the prompts, the tool results and the draft. This includes the app on Render, if it has the keys. Before using real customer data, remove the keys or filter the traces.

- **Nothing arrives?** Look for a line starting with `tracing` in the log or terminal. The usual causes are a wrong key or the other region's address. A Langfuse problem never stops a ticket.
- **One failed model call in a trace** is expected with `gpt-6-luna`. OpenAI rejects the first call that uses tools, and CrewAI tries again with a setting that works.
- **Usage:** a message about one topic uses about 23 Langfuse units. The free plan has 50,000 a month, and 50 such messages a day use about 34,500. Messages about two topics and `evaluate.py` runs use more.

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

It peaked at about 190 MB of memory with three messages at once, measured before tracing was added. Tracing added about 30 MB at startup on a Mac.

## Put it online with Render

The app's address is https://support-desk-agents-67cq.onrender.com (password needed). It only answers while the service is running in Render. These are the steps to set it up again.

1. At OpenAI, make a separate project and key for this app. Set a monthly limit and turn on **Enforce a hard limit**. A message uses about 2,200 input and 340 output tokens on average.
2. Push this folder to a private GitHub repository.
3. In [Render](https://render.com), create a **Web Service** from the repository. Choose **Docker** as the language and pick a plan.
4. Add the environment variables. `.env` is never uploaded, so the server needs its own copy.

   | Name | Value | Needed? |
   |---|---|---|
   | `OPENAI_API_KEY` | The key from step 1 | Yes |
   | `APP_PASSWORD` | A long random password. The app won't start without it | Yes |
   | `APP_USERNAME` | The login name | No, `support` if left out |
   | `OPENAI_MODEL` | The model | No, `openai/gpt-6-luna` if left out |
   | `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | Your Langfuse keys | Only for tracing |
   | `LANGFUSE_BASE_URL` | Your region's address, as in `.env` | Only for tracing |

5. Set the health check path to `/health` and auto-deploy to **After CI Checks Pass**.
6. Open the address. Check that it asks for the password, then send messages 1, 4 and 7 from `sample_messages.json`.
7. If you added the Langfuse keys, filter by the environment `live` in Langfuse. Expect one trace for each message, with the message and the draft in its `ticket` step. Then check the memory graph in Render against your plan's limit.

**To add Langfuse to a service that is already running,** add the three `LANGFUSE_` variables in Render, deploy again so the app reads them, and do step 7.

**If the address says "Service Suspended",** resume the service in Render, then check that it is running the latest commit.

To undo a bad release, use Render's rollback, or revert the commit and push.

## Limits

| Limit | Value | Where |
|---|---|---|
| Message length | 2,000 characters | `app/main.py` |
| Messages a day, everyone together | 50, counted in memory, so a restart resets it | `app/main.py` |
| Rounds and time for one agent | 8 rounds, 90 seconds | `app/agents.py` |

The app's own log records the topics, tool names and time taken, never the message or the email address. Langfuse traces do hold them.
