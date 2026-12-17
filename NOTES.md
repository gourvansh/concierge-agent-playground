# Notes

## How the agent is put together

**The model reads. The code decides what leaves the building.**

- `agent/llm.py` is my own tool loop around `client.messages.create`. Each event gets a fresh conversation, and the state lives in the store. It runs unchanged on `FakeAnthropic` and `anthropic.Anthropic()`.
- `agent/tools.py` holds the eight tools. Every handler checks the arguments against the current event (right member, right ticket, right vendor) and the ticket's state before it acts.
- `agent/compose.py` writes every vendor message. The model's draft is never sent. The job is rebuilt from the house allow-list: venue, date, time, guests, occasion in general words, dietary needs, and the house name and contacts.
- `agent/privacy.py` scans every outbound text one last time. It catches phones in any format (spaced, dashed, spelled out), every member's and family member's names, emails, address fragments, PIN codes and card details. If it finds anything, the text is refused and a person is alerted.
- `agent/verify.py` sorts each vendor reply with plain rules: confirmation, change, asks for personal details, cancelled, still working, other. A confirmation is checked field by field against the ticket. Any mismatch, or any detail the vendor leaves out, goes to a human. Only "other" goes to the model.
- **Exactly once.** Inbound message IDs are deduplicated. `create_ticket` and `propose_job` are idempotent. Each send uses a fixed idempotency key (`T-0001:job`, `:chase`, `:cancel`). After a timeout the send is retried with the same key, and the transport drops the repeat. Pressing approve a second time returns `already_sent`.
- **Silence.** One reminder after 15 quiet minutes. If there is still no reply 30 minutes later, a human takes over. A reply that stalls without confirming also goes to a human, 60 minutes after the job was sent.
- **Asking a human.** These go to a human: a vague request (status `needs_info`), a cancel when more than one booking is open, a second request for the same day (it could be a change or a duplicate), a venue not on our list, a date in the past, a disagreement between the model and a plain parse of the message, a failed model call, and a request the model ignored but the classifier thinks was real.

Choice made where the brief is unclear: **seating wishes** ("corner table", "with a view") are not on the allow-list, so they are held back and shown to the approver. Cancellations are carried out automatically (the vendor is told) only when exactly one booking is open. A person is always alerted.

## Numbers (`python bench.py`, fake model)

| | model calls | input tokens\* | output tokens\* | cost\* |
|---|---|---|---|---|
| Before: every event goes to the model | 77 | 125,930 | 5,337 | $0.0153 |
| After: classifier skips chatter, rules handle routine vendor replies | **56** | **95,049** | **4,493** | **$0.0118** |

\*Estimates: the fake model counts characters ÷ 4. The call counts are real. The outcome of all 11 scenarios is identical before and after, and `bench.py` asserts this. A booking takes 5 calls, about 1.1¢ per 10 bookings at Haiku 5.5 prices. The system prompt and tools are marked for prompt caching. On real Claude that should cut input cost on calls 2 to 5 of each turn, but I could not measure it without a key. I have no API key, so there are **no `--live` numbers**. `python bench.py --live` prints the real tokens, cost and time per scenario. My estimate for wall time is about 0.5 to 1 s per Haiku call, so 3 to 5 s per booking.

## The small model (`classifier/`)

TF-IDF on word 1-2 grams and character 2-5 grams, with logistic regression. Labels are cleaned first: repeated messages take their majority label (26 fixed), and 22 confident cross-validation contradictions are dropped. The weights are exported to JSON, so `predict.py` needs only the standard library and takes about 0.1 ms per message. The threshold is 0.40, below 0.5 on purpose because a missed request costs more than a false alarm. I added 116 hand-written training phrasings and kept 80 *different* ones for a held-out check.

| | accuracy | recall (requests) | false alarms |
|---|---|---|---|
| Grouped 5-fold CV (2,095 messages) | 0.970 | 0.998 | 60 |
| Held-out unseen phrasings (80) | 0.912 | **1.000** | 7 |

**Claude comparison: estimated, not measured** (no key). Haiku 5.5 at about 180 input and 3 output tokens per message comes to about $0.02 per 1,000 messages and 0.4 to 1 s each. The small model costs $0 and is thousands of times faster. `classifier/compare_llm.py` runs the real 100-message comparison when a key is set.

**Where it fits.** It runs before the model, in `agent/triage.py`. It may *skip* the model only when P(request) < 0.30 *and* the message has no action words (book, cancel, can you, ?, chahiye…), and never while we are waiting on that member for details. Its second job is a safety net: if it thinks a message is a request and the model did nothing, a person is alerted. **Proving it is safe to rely on:** run it in shadow mode next to the LLM for a few weeks. Have people label every disagreement and a random sample of skips. Turn on skipping only once missed requests among skipped messages are under about 0.5% with a confidence bound. After that, keep sampling skips weekly to catch drift (new slang, new services).

## What breaks first at 1,000 members and 50 bookings a day

1. **In-memory state.** A restart loses idempotency keys, timers and pending approvals, which is a double-send risk. I would move to Postgres: unique constraints on message IDs and on (ticket, purpose) send keys, and an outbox table so "decide to send" and "record that we sent" commit together.
2. **Concurrency.** WhatsApp webhooks arrive in parallel. The check-then-act in `first_time()` and the cancel logic need a database-level dedupe and one queue per member, so a member's events run in order.
3. **The approval queue becomes the bottleneck.** 50 jobs a day is fine for one person. Beyond that I would add an approval UI with edit-before-send, batching, and SLAs on stale proposals, which I don't alert on yet.
4. **The `tick()` scan over every ticket** should become scheduled jobs (a timer row per ticket).
5. The venue list and parsers are fixed. They need a venue catalogue and better date handling ("next Sat", "8ish").

## Unfinished / with another day

- No live Claude run, so the prompt and tool descriptions are unvalidated on real Haiku. That is the first thing I would do.
- No persistence (see above). No way to reply to the member (there is no tool for it in the world). Non-dining categories go straight to a person.
- A follow-up that supplies missing details opens a new ticket instead of completing the `needs_info` one.
- The approver can only approve, not edit a proposal or release a held-back detail such as seating.
- `verify.classify` is keyword-based. Unknown vendor phrasing falls to the model or a human, which is safe but sometimes noisy.

## How I used AI tools

I used Claude (Anthropic) as a coding assistant throughout. It helped me read `world/`, settle the design (code-owned outbound text, idempotency keys, rule-based reply checks), and write most of the implementation, the tests, the classifier pipeline and the hand-written phrasing sets. I reviewed the design, ran the scenarios, tests and a randomised stress run (600 random runs: no leaks, no duplicate sends, no wrong confirmations), and chose the trade-offs above.
