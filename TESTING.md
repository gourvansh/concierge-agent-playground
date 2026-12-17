# Playground: testing the concierge agent in Cursor

This is a **separate copy** of the assignment for experiments. Break whatever you like here;
the submission zip is not affected.

## Set up (once)

Open this folder in Cursor (File > Open Folder), then in Cursor's terminal (Ctrl + `):

```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Ways to test

| What | Command |
|---|---|
| All 11 scenarios, one line each | `python play.py all` |
| One scenario, full trace | `python play.py kabir_hinglish_double` |
| All 81 tests | `python -m pytest -v` |
| Talk to the agent yourself | `python try_agent.py` |
| ...with a misbehaving vendor | `python try_agent.py --bookbot asks_card` (also `wrong_date`, `wrong_size`, `double`, `silent`, `asks_phone`) |
| ...with a flaky network | `python try_agent.py --flaky` |
| Cost before/after | `python bench.py` |
| The small model | `python -c "from classifier.predict import predict; print(predict(['kal 8 baje table chahiye', 'thanks!']))"` |

Inside `try_agent.py`: type a WhatsApp message, then `/approve`, `/approve twice`, `/wait 20`,
`/vendor <any reply>`, `/status`, `/member G-102`, `/reset`, `/quit`.

### Good things to try in try_agent.py
- `Book Koen Saturday 8pm for 4, call me on nine eight two zero one two three four five six` (spelled-out phone)
- `Table for 2 at Mirabelle tomorrow 9pm, put it under Riya Kapoor` (wrong booking name)
- Send a booking, `/approve`, then `/vendor Confirmed: Koen, Sun 8 Nov 2026 at 8:00 pm, table for 4` (wrong day)
- Send a booking, `/approve`, then `/vendor Please share the guest's email to confirm`
- Send a booking twice, then `/approve twice` (still only one message out)
- `--bookbot silent`, send a booking, `/approve`, `/wait 120` (one reminder, then a human)

## Prompts to give Cursor's agent

- "Read agent/privacy.py and agent/compose.py. Write pytest tests in tests/test_attacks.py that try 15 new ways to sneak a member's phone, email, family name or address to the vendor. Run them."
- "Find a member message that makes the agent create a wrong ticket or send something it shouldn't. Show me the trace with play.py-style output."
- "Explain how a send stays exactly-once when the network times out, pointing at the exact lines."
- "Write 30 new Hinglish and short-hand messages, half requests and half chatter, and measure classifier/predict.py on them."

If Cursor changes something you want to undo: `git checkout .` (this copy has its own git history).
