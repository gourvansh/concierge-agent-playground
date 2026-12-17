"""The agent's memory: tickets, proposals, alerts, and what has been seen and sent.

Kept in memory for this exercise. Every identifier that guards "exactly once"
(message ids, ticket keys, idempotency keys) lives here, so moving to a real
database is a matter of turning these sets into unique constraints.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

STATUSES = ("open", "needs_info", "awaiting_approval", "sent", "confirmed", "needs_human", "cancelled")


@dataclass
class Ticket:
    ticket_id: str
    member_id: str
    group_id: str
    category: str
    request_summary: str
    request_text: str          # the member's own words; internal only, never sent
    source_message_id: str
    created_at: datetime
    venue: str | None = None
    date: str | None = None    # ISO yyyy-mm-dd
    time: str | None = None    # HH:MM, 24 hour
    party_size: int | None = None
    status: str = "open"
    vendor_id: str | None = None
    proposal_id: str | None = None
    job_sent: bool = False     # the approved first message has gone out
    sent_at: datetime | None = None
    last_vendor_at: datetime | None = None
    chased_at: datetime | None = None
    cancel_sent: bool = False
    vendor_ref: str | None = None
    vendor_replies: list[str] = field(default_factory=list)
    free_messages: int = 0     # follow-ups the model wrote (after approval)
    private_request: bool = False  # vendor asked for personal details: no more model-written messages
    history: list[tuple[datetime, str]] = field(default_factory=list)

    def missing(self) -> list[str]:
        names = (("venue", self.venue), ("date", self.date), ("time", self.time), ("party size", self.party_size))
        return [name for name, value in names if not value]

    def public(self) -> dict:
        return {
            "ticket_id": self.ticket_id, "member_id": self.member_id, "status": self.status,
            "category": self.category, "venue": self.venue, "date": self.date, "time": self.time,
            "party_size": self.party_size, "vendor_id": self.vendor_id, "proposal_id": self.proposal_id,
            "vendor_ref": self.vendor_ref,
            "history": [f"{at:%H:%M} {what}" for at, what in self.history],
        }

    def brief(self) -> str:
        """One line for the model's context. No personal details."""
        return (f"{self.ticket_id} status={self.status} category={self.category} venue={self.venue} "
                f"date={self.date} time={self.time} party_size={self.party_size}")


@dataclass
class Proposal:
    proposal_id: str
    ticket_id: str
    vendor_id: str
    outbound_message: str
    held_back: list[str]
    model_draft: str
    created_at: datetime
    state: str = "pending"     # pending, sending, sent, withdrawn, failed
    approved_by: str | None = None
    sent_message_id: str | None = None

    def public(self) -> dict:
        return {"proposal_id": self.proposal_id, "ticket_id": self.ticket_id, "vendor_id": self.vendor_id,
                "outbound_message": self.outbound_message, "held_back": list(self.held_back)}


@dataclass
class Alert:
    ticket_id: str
    reason: str
    kind: str
    at: datetime
    group_id: str | None = None

    def public(self) -> dict:
        out = {"ticket_id": self.ticket_id, "reason": self.reason, "kind": self.kind, "at": self.at.isoformat()}
        if self.group_id:
            out["group_id"] = self.group_id
        return out


class Store:
    def __init__(self):
        self.tickets: dict[str, Ticket] = {}
        self.proposals: dict[str, Proposal] = {}
        self.alerts: list[Alert] = []
        self.seen_messages: set[str] = set()
        self.receipts: dict[str, dict] = {}   # idempotency key -> transport receipt
        self._alert_keys: set[tuple[str, str]] = set()
        self._ticket_seq = 0
        self._proposal_seq = 0

    def new_ticket_id(self) -> str:
        self._ticket_seq += 1
        return f"T-{self._ticket_seq:04d}"

    def new_proposal_id(self) -> str:
        self._proposal_seq += 1
        return f"P-{self._proposal_seq:04d}"

    def first_time(self, key: str) -> bool:
        """True the first time `key` is seen. Used to drop duplicate inbound messages."""
        if key in self.seen_messages:
            return False
        self.seen_messages.add(key)
        return True

    def live_tickets(self, member_id: str) -> list[Ticket]:
        return [t for t in self.tickets.values() if t.member_id == member_id and t.status != "cancelled"]

    def alert(self, ticket_id: str, kind: str, reason: str, at: datetime, group_id: str | None = None) -> bool:
        """Raise an alert once per (ticket, kind). Returns False if it was already raised."""
        key = (ticket_id, kind)
        if key in self._alert_keys:
            return False
        self._alert_keys.add(key)
        self.alerts.append(Alert(ticket_id=ticket_id, reason=reason, kind=kind, at=at, group_id=group_id))
        return True
