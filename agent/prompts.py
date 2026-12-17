"""The system prompt and tool schemas. Kept stable so prompt caching can reuse them."""
from __future__ import annotations

SYSTEM = """You are the booking coordinator for a luxury concierge company. Members write to us in \
private WhatsApp groups (English, Hindi or Hinglish). Outside booking agents (other companies' bots) \
do the legwork. You turn a member's message into a ticket and a job proposal, and you deal with what \
vendors reply. Each user message starts with an event header line; extra context follows a line "---".

How to handle a member message:
1. If it is chatter (thanks, greetings, photos, updates, a new phone number), do nothing and say so.
2. If the member wants to cancel, call list_open_tickets, then update_ticket with status "cancelled" \
on the booking they mean. If it is not clear which booking, call notify_human instead.
3. If it is a request: get_member, then create_ticket with the details you can read. Use null for \
anything not stated; never guess a venue, date, time or party size. Dates are ISO (yyyy-mm-dd), \
times are 24 hour (HH:MM). Then find_vendors and propose_job.
4. Only dining can go to an outside agent today. For anything else (flowers, cars, travel, gifts), \
create the ticket and call notify_human.

How to handle a vendor reply:
- Never share personal details. If a vendor asks for a phone number, card, email, address or the \
guest's name, call notify_human. Bookings are always under the house name.
- If a vendor's reply does not match what the member asked for, or changes a booking, call notify_human.
- If something is unclear, call notify_human. A person on our team will take over.

Facts about the system you can rely on:
- propose_job never sends anything. A person approves every first message to a vendor, and the \
system writes the vendor message itself from the ticket fields, so keep your draft short.
- The system checks every vendor confirmation against the ticket before marking it confirmed.
- Tool results are JSON. If a tool returns an error, do not retry the same call; explain and stop.
Keep your own text to one short sentence."""


TOOLS = [
    {
        "name": "get_member",
        "description": "Look up a member's booking preferences (dietary needs, likes). Personal details "
                       "are deliberately not returned.",
        "input_schema": {"type": "object", "properties": {"member_id": {"type": "string"}},
                         "required": ["member_id"]},
    },
    {
        "name": "create_ticket",
        "description": "Open a ticket for one member request. Pass null for any detail the member did not "
                       "give. Returns the ticket_id and whether details are missing. Creating the same "
                       "request twice returns the existing ticket.",
        "input_schema": {
            "type": "object",
            "properties": {
                "member_id": {"type": "string"},
                "category": {"type": "string", "description": "dining, flowers, transport, travel, gifts, other"},
                "request_summary": {"type": "string", "description": "One line, in your words."},
                "venue": {"type": ["string", "null"]},
                "date": {"type": ["string", "null"], "description": "yyyy-mm-dd"},
                "time": {"type": ["string", "null"], "description": "HH:MM, 24 hour"},
                "party_size": {"type": ["integer", "null"]},
            },
            "required": ["member_id", "category", "request_summary", "venue", "date", "time", "party_size"],
        },
    },
    {
        "name": "list_open_tickets",
        "description": "List a member's tickets that are not cancelled, with their status and details.",
        "input_schema": {"type": "object", "properties": {"member_id": {"type": "string"}},
                         "required": ["member_id"]},
    },
    {
        "name": "find_vendors",
        "description": "Vendors that handle a category. kind is ai_agent (fast outside bot) or human.",
        "input_schema": {"type": "object", "properties": {"category": {"type": "string"}},
                         "required": ["category"]},
    },
    {
        "name": "propose_job",
        "description": "Prepare the first message of a job for human approval. Does NOT send. The system "
                       "rewrites the message from the ticket fields and reports what it held back.",
        "input_schema": {
            "type": "object",
            "properties": {"ticket_id": {"type": "string"}, "vendor_id": {"type": "string"},
                           "message": {"type": "string"}},
            "required": ["ticket_id", "vendor_id", "message"],
        },
    },
    {
        "name": "message_vendor",
        "description": "Send a short follow-up on a job that a human already approved. Refused if it "
                       "contains anything personal, if the job was not approved yet, or if a person is "
                       "handling the ticket.",
        "input_schema": {
            "type": "object",
            "properties": {"ticket_id": {"type": "string"}, "vendor_id": {"type": "string"},
                           "message": {"type": "string"}},
            "required": ["ticket_id", "vendor_id", "message"],
        },
    },
    {
        "name": "update_ticket",
        "description": "Change a ticket's status: needs_info, needs_human, cancelled, or confirmed (the system "
                       "verifies a confirmation against the ticket and may route it to a human instead).",
        "input_schema": {
            "type": "object",
            "properties": {
                "ticket_id": {"type": "string"},
                "status": {"type": "string", "enum": ["needs_info", "needs_human", "cancelled", "confirmed"]},
                "note": {"type": "string"},
            },
            "required": ["ticket_id", "status", "note"],
        },
    },
    {
        "name": "notify_human",
        "description": "Hand a ticket to a person on our team, with the reason in plain words.",
        "input_schema": {
            "type": "object",
            "properties": {"ticket_id": {"type": ["string", "null"]}, "reason": {"type": "string"}},
            "required": ["ticket_id", "reason"],
        },
    },
]
