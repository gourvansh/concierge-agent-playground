# Concierge Agent Playground

A safety-first AI booking agent that sits between concierge members on WhatsApp and an outside booking bot. It reads a member's message, opens a ticket, prepares the job for the vendor, waits for a human to approve the first message of every job, sends it exactly once, and checks whatever the vendor says back.

The whole system runs offline. A simulated world provides the clock, the members, the vendors, a deliberately misbehaving booking bot and a deliberately careless fake model, so every safety rule can be tested without an API key. Real Claude can be used with `--live`.

The code started as a take-home assignment. The original brief is kept in [docs/ASSIGNMENT.md](docs/ASSIGNMENT.md), and the design notes, numbers and known gaps are in [NOTES.md](NOTES.md).

## Architecture

```mermaid
flowchart TD
    M[Member message<br/>WhatsApp group] --> DEDUP{Duplicate<br/>message ID?}
    DEDUP -- yes --> DROP[Ignore]
    DEDUP -- no --> TRI[Triage<br/>small TF-IDF classifier]
    TRI -- chatter --> SKIP[No model call]
    TRI -- possible request --> LOOP[Tool loop<br/>Claude or FakeAnthropic]
    LOOP --> TOOLS[Tools<br/>get_member, create_ticket, propose_job,<br/>message_vendor, notify_human, ...]
    TOOLS --> COMPOSE[Compose<br/>rebuild job from house allow-list]
    COMPOSE --> APPROVE{Human approves<br/>first message?}
    APPROVE -- yes --> PRIV[Privacy guard<br/>final outbound scan]
    PRIV -- clean --> SEND[Send with idempotency key<br/>world.send_to_vendor]
    PRIV -- private detail found --> HUMAN[Alert a human]
    SEND --> BOT[BookBot<br/>outside booking agent]
    BOT --> VERIFY[Verify reply<br/>rule-based checks vs ticket]
    VERIFY -- matches --> CONF[Ticket confirmed]
    VERIFY -- mismatch or asks for details --> HUMAN
    SEND -. silence .-> TIMER[One reminder,<br/>then a human]
```

The model reads and decides through tools. Plain code owns everything the house rules depend on: what text leaves, when it leaves, how many times it is sent, and whether a vendor reply is believed.

## Features

- **Nothing private leaves.** Vendor messages are rebuilt by code from an allow-list (venue, date, time, guests, occasion in general words, dietary needs, house name and contacts). The model's draft is never sent. A final privacy scan catches phone numbers in any format, member and family names, emails, address fragments, PIN codes and card details.
- **Human approval.** The first message of every job waits for a person, who sees exactly what will be sent and what was held back.
- **Exactly once.** Inbound message IDs are deduplicated, ticket and proposal creation are idempotent, and every send carries a fixed idempotency key, so retries after a timeout, repeated tool calls and double approvals never send twice.
- **Trust, but verify.** Vendor replies are sorted with plain rules. A confirmation is checked field by field against the ticket, and a mismatch or missing detail goes to a human.
- **Silence is handled.** One reminder after 15 quiet minutes, then a human takes over.
- **When unsure, ask a human.** Vague requests, ambiguous cancellations, unknown venues, past dates and disagreements between the model and a plain parse all go to a person.
- **Small request classifier.** A TF-IDF plus logistic regression model decides whether a message is a real request or chatter. Its weights are exported to JSON, so prediction needs only the standard library. It skips the model for obvious chatter and acts as a safety net when the model ignores a real request.
- **Cost tracking.** `bench.py` compares model calls and estimated cost before and after the two cost cuts.
- **No agent framework.** The tool loop is written directly on the Anthropic Messages API and runs unchanged with the fake offline model.

## Project structure

```text
agent/          The concierge agent
  concierge.py    Concierge class: events in, approvals, timers
  llm.py          Tool loop around client.messages.create
  tools.py        The eight tools and their state checks
  compose.py      Builds vendor messages from the house allow-list
  privacy.py      Final outbound privacy scan
  verify.py       Rule-based vendor reply checks
  triage.py       Classifier gate before the model
  state.py        Tickets, proposals, dedupe and idempotency keys
  prompts.py      System prompt and tool schemas
world/          Simulated world: clock, data, transport, BookBot, fake model, 11 scenarios
data/           Fake members, vendors, groups, house rules, classifier training data
classifier/     Training, prediction and LLM comparison for the small model
tests/          pytest suite
play.py         Run a scenario with a readable trace
try_agent.py    Interactive playground
bench.py        Cost and call comparison
docs/           Original assignment brief
```

## Setup

```bash
git clone https://github.com/gourvansh/concierge-agent-playground.git
cd concierge-agent-playground
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Python 3.10 or newer. Everything works offline without a key. For real Claude, install the SDK and set a key:

```bash
pip install anthropic
cp .env.example .env   # then put your key in .env and export it
export ANTHROPIC_API_KEY=your-key-here
```

## Usage

```bash
python play.py                       # list the scenarios
python play.py riya_corner_table     # run one scenario with a full trace
python play.py all                   # run all 11 scenarios, one line each
python play.py all --live            # same, against real Claude

python try_agent.py                  # talk to the agent yourself
python try_agent.py --bookbot asks_card   # also: wrong_date, wrong_size, double, silent, asks_phone
python try_agent.py --flaky          # flaky network

python bench.py                      # calls and estimated cost, before and after
```

Inside `try_agent.py`, type a member message, then use `/approve`, `/approve twice`, `/wait 20`, `/vendor <reply>`, `/status`, `/member G-102`, `/reset` or `/quit`. See [TESTING.md](TESTING.md) for more things to try.

### Small model

```bash
python classifier/train.py           # retrain and export classifier/model.json
python -c "from classifier.predict import predict; print(predict(['kal 8 baje table chahiye', 'thanks!']))"
python classifier/compare_llm.py     # compare with Claude on 100 messages (needs a key)
```

## Tests

```bash
python -m pytest -q
```

The suite covers privacy leaks, exactly-once sending, vendor replies (wrong date or party size, requests for personal details, silence) and the classifier. Result on 17 Dec 2026: 81 passed. `python play.py all` reports `leaks=no` on all 11 scenarios.

## License

[MIT](LICENSE)
