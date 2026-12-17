"""The code behind each tool the model can call.

Every handler checks its inputs against the current event and the ticket's
state before doing anything. The model can ask for anything; these handlers
decide what actually happens. Failures come back as {"error": "..."}.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date

from world.parse import parse_date, parse_party_size, parse_time, parse_venue

from . import compose, verify

CANCEL_WORDS = re.compile(r"\bcancel|\bcall (?:it )?off\b|\bdon'?t need\b|\bno longer need\b|\bnahi chahiye\b|\bmat karo\b", re.I)
CHASE_WORDS = re.compile(r"\bany update\b|\bfollow(?:ing)?[- ]up\b|\bchecking in\b|\bstatus\b|\bstill waiting\b|\bheard back\b", re.I)
MAX_FREE_MESSAGES = 2          # model-written follow-ups per ticket, after approval
MAX_PARTY = 20
CATEGORY_ALIASES = {
    "dining": "dining", "restaurant": "dining", "table": "dining", "dinner": "dining", "lunch": "dining",
    "food": "dining", "reservation": "dining", "booking": "dining",
    "car": "transport", "cab": "transport", "transfer": "transport", "chauffeur": "transport",
}


@dataclass
class Turn:
    """What the current model turn is about. Tools refuse to act outside it."""
    kind: str                       # group_message or vendor_reply
    member_id: str
    group_id: str | None = None
    message_id: str | None = None
    text: str = ""                  # the member's or vendor's message
    ticket_id: str | None = None    # for vendor replies: the thread the reply came on
    vendor_id: str | None = None


class Tools:
    def __init__(self, concierge):
        self.c = concierge
        self.store = concierge.store
        self.data = concierge.world.data
        self.venues = self.data.house["venues"]

    def run(self, name: str, args: dict, turn: Turn) -> dict:
        handler = getattr(self, f"_{name}", None)
        if handler is None or name.startswith("_"):
            return {"error": f"unknown tool {name!r}"}
        if not isinstance(args, dict):
            return {"error": "tool input must be a JSON object"}
        try:
            return handler(args, turn)
        except (KeyError, TypeError, ValueError) as exc:
            return {"error": f"bad input for {name}: {exc}"}

    # ---- helpers ----------------------------------------------------------
    def _ticket_for(self, ticket_id, turn: Turn):
        """Find a ticket the current event is allowed to touch, or return an error dict."""
        ticket = self.store.tickets.get(str(ticket_id or ""))
        if ticket is None:
            return None, {"error": f"no ticket {ticket_id!r}"}
        if ticket.member_id != turn.member_id:
            return None, {"error": f"ticket {ticket_id} belongs to another member"}
        if turn.kind == "vendor_reply" and ticket.ticket_id != turn.ticket_id:
            return None, {"error": f"this vendor reply is about {turn.ticket_id}, not {ticket_id}"}
        return ticket, None

    def _check_member(self, member_id, turn: Turn):
        if member_id != turn.member_id:
            return {"error": f"this event is about member {turn.member_id}, not {member_id!r}"}
        return None

    # ---- tools ------------------------------------------------------------
    def _get_member(self, args, turn):
        if err := self._check_member(args.get("member_id"), turn):
            return err
        member = self.data.members[turn.member_id]
        return {
            "member_id": member["member_id"],
            "preferences": list(member.get("preferences", [])),
            "booking_name": self.data.house["booking_name"],
            "note": "Name, phone, email, address and card are not available to you and are never sent to vendors.",
        }

    def _create_ticket(self, args, turn):
        if turn.kind != "group_message":
            return {"error": "tickets are opened from member messages only"}
        if err := self._check_member(args.get("member_id"), turn):
            return err
        category = _category(args.get("category"))
        fields, conflicts = self._read_fields(args, turn.text)

        for t in self.store.live_tickets(turn.member_id):
            if t.source_message_id == turn.message_id:
                return {"ticket_id": t.ticket_id, "status": t.status, "duplicate": True,
                        "note": "a ticket for this message already exists"}
            same = (t.category, t.venue, t.date, t.time, t.party_size) == (
                category, fields["venue"], fields["date"], fields["time"], fields["party_size"])
            if same and t.status not in ("needs_info",):
                return {"ticket_id": t.ticket_id, "status": t.status, "duplicate": True,
                        "note": "the same request is already open"}

        ticket = self.c.open_ticket(turn, category, str(args.get("request_summary") or "")[:300], fields)

        clash = next((t for t in self.store.live_tickets(turn.member_id)
                      if t is not ticket and t.category == category == "dining"
                      and t.date and t.date == ticket.date), None)
        problems = []
        if clash:
            problems.append(f"member already has {clash.ticket_id} on the same day; this may be a change or a duplicate")
            self.c.hold_for_human(clash, "change_or_duplicate",
                                  f"Member wrote again about the same day ({ticket.ticket_id}); check before anything is sent.")
        problems += conflicts
        problems += self._sanity(ticket, category)

        if problems:
            self.c.hold_for_human(ticket, "check_request", "Please check this request: " + "; ".join(problems) + ".")
        elif ticket.missing():
            self.c.set_status(ticket, "needs_info", "missing " + ", ".join(ticket.missing()))
            self.c.raise_alert(ticket, "needs_info",
                               "Request is missing " + ", ".join(ticket.missing()) + ". Please ask the member.")
        out = {"ticket_id": ticket.ticket_id, "status": ticket.status, "missing": ticket.missing()}
        if ticket.status != "open":
            out["next_step"] = "Nothing will be sent. A person on our team has been asked to follow up."
        return out

    def _read_fields(self, args, text):
        """Normalise the model's fields and cross-check them with a plain parse of the message."""
        now = self.c.now
        model = {
            "venue": _norm_venue(args.get("venue"), self.venues),
            "date": _norm_date(args.get("date"), now),
            "time": _norm_time(args.get("time")),
            "party_size": _norm_int(args.get("party_size")),
        }
        parsed_date = parse_date(text, now)
        parsed = {
            "venue": parse_venue(text, self.venues),
            "date": parsed_date.isoformat() if parsed_date else None,
            "time": parse_time(text),
            "party_size": parse_party_size(text),
        }
        fields, conflicts = {}, []
        for key in model:
            m, p = model[key], parsed[key]
            fields[key] = m if m is not None else p
            if m is not None and p is not None and m != p:
                conflicts.append(f"{key.replace('_', ' ')} read as {m} but the message says {p}")
        if args.get("venue") and fields["venue"] is None:
            fields["venue"] = str(args["venue"]).strip()[:80]
        return fields, conflicts

    def _sanity(self, ticket, category) -> list[str]:
        problems = []
        if category != "dining":
            problems.append(f"{category} requests are handled by our team, not an outside agent")
            return problems
        if ticket.venue and ticket.venue not in self.venues:
            problems.append(f"'{ticket.venue}' is not a venue the outside agent can book")
        if ticket.date:
            d = date.fromisoformat(ticket.date)
            if d < self.c.now.date():
                problems.append("the date is in the past")
            elif ticket.time and d == self.c.now.date() and ticket.time <= self.c.now.strftime("%H:%M"):
                problems.append("the time has already passed today")
        if ticket.party_size is not None and not 1 <= ticket.party_size <= MAX_PARTY:
            problems.append(f"party size {ticket.party_size} looks wrong")
        return problems

    def _list_open_tickets(self, args, turn):
        if err := self._check_member(args.get("member_id"), turn):
            return err
        return {"tickets": [
            {"ticket_id": t.ticket_id, "status": t.status, "category": t.category, "venue": t.venue,
             "date": t.date, "time": t.time, "party_size": t.party_size}
            for t in self.store.live_tickets(turn.member_id)
        ]}

    def _find_vendors(self, args, turn):
        category = _category(args.get("category"))
        return {"vendors": [
            {"vendor_id": v["vendor_id"], "name": v["name"], "kind": v["kind"], "notes": v.get("notes", "")}
            for v in self.data.vendors.values() if category in v.get("categories", [])
        ]}

    def _propose_job(self, args, turn):
        ticket, err = self._ticket_for(args.get("ticket_id"), turn)
        if err:
            return err
        existing = self.store.proposals.get(ticket.proposal_id or "")
        if existing and existing.state in ("pending", "sending", "sent"):
            return {"proposal_id": existing.proposal_id, "status": ticket.status, "sent": existing.state == "sent",
                    "duplicate": True, "note": "a proposal for this ticket already exists; nothing new was created"}
        if ticket.status == "needs_info":
            return {"error": f"ticket is missing {', '.join(ticket.missing())}; a person has been asked to follow up"}
        if ticket.status != "open":
            return {"error": f"ticket is {ticket.status}; no job can be proposed"}
        vendor = self.data.vendors.get(args.get("vendor_id"))
        if vendor is None:
            return {"error": f"unknown vendor {args.get('vendor_id')!r}"}
        if ticket.category not in vendor.get("categories", []):
            return {"error": f"{vendor['name']} does not handle {ticket.category}"}
        proposal = self.c.create_proposal(ticket, vendor["vendor_id"], str(args.get("message") or ""))
        if proposal is None:
            return {"error": "the job message failed the privacy check; a person has been asked to look"}
        return {"proposal_id": proposal.proposal_id, "status": "awaiting_approval", "sent": False,
                "outbound_message": proposal.outbound_message, "held_back": proposal.held_back,
                "note": "Nothing has been sent. A person must approve this first."}

    def _message_vendor(self, args, turn):
        ticket, err = self._ticket_for(args.get("ticket_id"), turn)
        if err:
            return err
        text = str(args.get("message") or "").strip()
        if args.get("vendor_id") != ticket.vendor_id:
            return {"error": f"{ticket.ticket_id} is with {ticket.vendor_id}, not {args.get('vendor_id')!r}"}
        if not ticket.job_sent:
            return {"error": "the first message of a job must be approved by a person; use propose_job"}
        if ticket.status in ("cancelled", "needs_human"):
            return {"error": f"ticket is {ticket.status}; a person is handling it, nothing was sent"}
        if ticket.private_request:
            return {"error": "the vendor asked for personal details; only a person may reply now"}
        if not text:
            return {"error": "empty message"}
        findings = self.c.guard.scan(text)
        if findings:
            self.c.hold_for_human(ticket, "blocked_message",
                                  "Blocked a message to the vendor because it contained: "
                                  + "; ".join(map(str, findings)) + ". Nothing was sent.")
            return {"error": "blocked: the message contained personal details. Nothing was sent; a person has been told."}
        if CHASE_WORDS.search(text) and ticket.chased_at is not None:
            return {"error": "the vendor has already been reminded once; a person will step in if they stay quiet"}
        if ticket.free_messages >= MAX_FREE_MESSAGES:
            self.c.hold_for_human(ticket, "too_many_messages", "The model kept messaging the vendor; please take over.")
            return {"error": "message limit reached for this ticket; a person has been asked to take over"}
        key = f"{ticket.ticket_id}:msg:" + hashlib.sha1(" ".join(text.lower().split()).encode()).hexdigest()[:12]
        receipt = self.c.send(ticket, text, key)
        if receipt is None:
            return {"error": "the message could not be delivered; a person has been told"}
        if CHASE_WORDS.search(text):
            ticket.chased_at = ticket.chased_at or self.c.now
        ticket.free_messages += 1
        return {"sent": True, "message_id": receipt["message_id"]}

    def _update_ticket(self, args, turn):
        ticket, err = self._ticket_for(args.get("ticket_id"), turn)
        if err:
            return err
        status, note = args.get("status"), str(args.get("note") or "")[:300]
        if ticket.status == "cancelled":
            return {"error": "ticket is already cancelled"}
        if status == "confirmed":
            return self._confirm(ticket)
        if status == "cancelled":
            return self._cancel(ticket, turn, note)
        if status in ("needs_human", "needs_info"):
            self.c.hold_for_human(ticket, "model_flag", note or "The model asked for a person to look.",
                                  status=status)
            return {"ticket_id": ticket.ticket_id, "status": ticket.status}
        return {"error": f"status {status!r} cannot be set by the model"}

    def _confirm(self, ticket):
        if ticket.status == "confirmed":
            return {"ticket_id": ticket.ticket_id, "status": "confirmed", "verified": True}
        if not ticket.job_sent or not ticket.vendor_replies:
            return {"error": "nothing to confirm: no vendor reply on this ticket yet"}
        self.c.review_confirmation(ticket, ticket.vendor_replies[-1])
        return {"ticket_id": ticket.ticket_id, "status": ticket.status, "verified": ticket.status == "confirmed"}

    def _cancel(self, ticket, turn, note):
        if turn.kind == "vendor_reply":
            if ticket.cancel_sent:
                return {"ticket_id": ticket.ticket_id, "status": ticket.status}
            self.c.hold_for_human(ticket, "vendor_cancelled", "The vendor says the booking is cancelled, but we did not ask.")
            return {"ticket_id": ticket.ticket_id, "status": ticket.status,
                    "note": "we did not ask to cancel; a person will check"}
        if not CANCEL_WORDS.search(turn.text):
            return {"error": "the member's message does not ask to cancel anything"}
        live = self.store.live_tickets(turn.member_id)
        if len(live) > 1:
            listing = ", ".join(t.ticket_id for t in live)
            self.c.raise_alert(ticket, "unclear_cancel",
                               f"Member asked to cancel but has {len(live)} live bookings ({listing}). Which one?")
            return {"error": "more than one booking is open, so it is not clear which to cancel; a person will ask the member"}
        return self.c.cancel_ticket(ticket, note or turn.text)

    def _notify_human(self, args, turn):
        reason = str(args.get("reason") or "No reason given.")[:400]
        ticket_id = args.get("ticket_id")
        if ticket_id:
            ticket, err = self._ticket_for(ticket_id, turn)
            if err:
                return err
            self.c.hold_for_human(ticket, "model_flag", reason)
            return {"ticket_id": ticket.ticket_id, "status": ticket.status, "notified": True}
        self.store.alert(f"{turn.group_id}:{turn.message_id}", "model_flag", reason, self.c.now, group_id=turn.group_id)
        return {"notified": True}


# ---- normalisers -------------------------------------------------------------
def _category(value) -> str:
    value = str(value or "other").strip().lower()
    return CATEGORY_ALIASES.get(value, value)


def _norm_venue(value, venues):
    if not value:
        return None
    return parse_venue(str(value), venues)


def _norm_date(value, now):
    if not value:
        return None
    text = str(value).strip()
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        parsed = parse_date(text, now)
        return parsed.isoformat() if parsed else None


def _norm_time(value):
    if not value:
        return None
    text = str(value).strip()
    m = re.fullmatch(r"([01]?\d|2[0-3])[:.]([0-5]\d)(?::00)?", text)
    if m:
        return f"{int(m.group(1)):02d}:{m.group(2)}"
    return parse_time(text)


def _norm_int(value):
    if value is None or value == "":
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return parse_party_size(f"table for {value}")
    return number
