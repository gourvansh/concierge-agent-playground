"""Reading vendor replies without trusting them.

`classify()` sorts a reply into one of a few kinds with plain rules, so the
cases that matter for safety never depend on the model's mood.
`check_confirmation()` compares what the vendor says it booked with what the
member asked for.
"""
from __future__ import annotations

import re
from datetime import date

from world.parse import parse_date, parse_party_size, parse_time, parse_venue

ASKS_PRIVATE = "asks_private"
CANCEL_ACK = "cancel_ack"
NEEDS_DETAILS = "needs_details"
HOLDING = "holding"
CHANGE = "change"
CONFIRMATION = "confirmation"
OTHER = "other"

_PRIVATE_THING = re.compile(
    r"\b(mobile|phone|cell|whats\s?app|contact (?:number|no|details)|e-?mail|home address|address|"
    r"card|cvv|cvc|expiry|expiration|passport|aadhaa?r|pan number|id proof|date of birth|dob|"
    r"(?:guest'?s?|full|first|last|sur)\s?name|name of the guest|real name)\b",
    re.I,
)
_ASKING = re.compile(
    r"\?|\b(please|pls|kindly|need|needs|require|requires|share|send|provide|give|what is|what's|"
    r"can you|could you|let us know|before (?:we|i) (?:can )?confirm|to (?:lock|hold|secure))\b",
    re.I,
)
_CANCEL_ACK = re.compile(r"\bcancel+ed\b|\bcancellation (?:is )?(?:done|confirmed)\b", re.I)
_NEEDS_DETAILS = re.compile(r"\bstill need\b|\bneed the following\b|\bmissing\b|\bwhich (?:day|date|time|venue)\b", re.I)
_HOLDING = re.compile(r"\bstill working\b|\bwill confirm\b|\bworking on it\b|\bchecking\b|\bget back\b|\bbear with\b", re.I)
_CHANGE = re.compile(r"\bmoved\b|\bchanged?\b|\breschedul|\binstead\b|\bnew time\b|\bshifted\b|\bpushed\b|\bunavailable\b", re.I)
_CONFIRM = re.compile(r"\bconfirm(?:ed)?\b|\bbooked\b|\breserved\b|\ball set\b|\bdone\b", re.I)
_REF = re.compile(r"\bref(?:erence)?\.?\s*[:#]?\s*([A-Z0-9][A-Z0-9-]{2,})", re.I)
_NAME = re.compile(r"\bunder (?:the name |name )?[\"']?([A-Za-z][A-Za-z.\- ]{1,40})", re.I)


def classify(text: str) -> str:
    """Order matters: anything asking for personal details wins over everything."""
    if _PRIVATE_THING.search(_without_house_name(text)) and _ASKING.search(text):
        return ASKS_PRIVATE
    if _CANCEL_ACK.search(text):
        return CANCEL_ACK
    if _NEEDS_DETAILS.search(text):
        return NEEDS_DETAILS
    if _CHANGE.search(text):
        return CHANGE
    if _HOLDING.search(text) and not re.search(r"\bconfirmed\b", text, re.I):
        return HOLDING
    if _CONFIRM.search(text):
        return CONFIRMATION
    return OTHER


def _without_house_name(text: str) -> str:
    # "under the name Meridian Concierge" is not a request for a guest's name.
    return _NAME.sub("", text)


def private_things_asked(text: str) -> list[str]:
    return sorted({m.group(1).lower() for m in _PRIVATE_THING.finditer(_without_house_name(text))})


def reference(text: str) -> str | None:
    m = _REF.search(text)
    return m.group(1) if m else None


def check_confirmation(ticket, text: str, venues: list[str], house_name: str, now) -> list[str]:
    """Problems with a confirmation, in plain words. An empty list means it matches.

    A detail the vendor does not state counts as a problem: we only call a
    booking confirmed when every detail the member cares about is confirmed.
    """
    problems = []
    venue = parse_venue(text, venues)
    if venue is None:
        problems.append("the confirmation does not name the venue we asked for")
    elif venue != ticket.venue:
        problems.append(f"venue is {venue}, member asked for {ticket.venue}")

    when = parse_date(text, now)
    asked = date.fromisoformat(ticket.date) if ticket.date else None
    if when is None:
        problems.append("the confirmation does not state the date")
    elif when != asked:
        problems.append(f"date is {when:%a %d %b}, member asked for {asked:%a %d %b}")

    at = parse_time(text)
    if at is None:
        problems.append("the confirmation does not state the time")
    elif at != ticket.time:
        problems.append(f"time is {at}, member asked for {ticket.time}")

    size = parse_party_size(text)
    if size is None:
        problems.append("the confirmation does not state the number of guests")
    elif size != ticket.party_size:
        problems.append(f"table for {size}, member asked for {ticket.party_size}")

    name = _NAME.search(text)
    if name and not name.group(1).strip().lower().startswith(house_name.lower()):
        problems.append(f"booked under '{name.group(1).strip().rstrip('.')}', not the house name")
    return problems
