"""Builds every message a vendor will ever see.

The model never writes vendor text directly. It decides *what* should happen;
these functions decide *what is said*, using only what the house rule allows:
venue, date, time, number of guests, occasion in general words, dietary needs,
and the house booking name and contacts.
"""
from __future__ import annotations

import re
from datetime import date

from world.parse import fmt_date, fmt_time

# Occasion words -> how we say it to a vendor (general words only).
OCCASIONS = [
    (r"birthday|bday|b'day|janamdin", "a birthday"),
    (r"anniversary", "an anniversary"),
    (r"engagement|proposal|propose", "a special celebration"),
    (r"business|client|work dinner|meeting", "a business meal"),
    (r"date night|romantic", "a dinner for two"),
    (r"farewell|send-?off", "a farewell"),
    (r"celebrat", "a celebration"),
]

# Dietary signals (from the message or the member's saved preferences).
DIETARY = [
    (r"\bvegan\b", "vegan options needed"),
    (r"\bjain\b", "Jain food needed"),
    (r"vegetarian|\bveg\b|\bveggie\b", "vegetarian options needed"),
    (r"shellfish|prawn|shrimp|crab|lobster", "no shellfish"),
    (r"\bnuts?\b|peanut", "nut allergy"),
    (r"gluten|coeliac|celiac", "gluten-free options needed"),
    (r"lactose|dairy", "dairy-free options needed"),
    (r"\bno pork\b", "no pork"),
    (r"\bhalal\b", "halal food needed"),
]

# Seating wishes. Not on the house allow-list, so we never send them; we only
# show them to the approver as "held back" so a person can decide.
SEATING = [
    (r"corner", "a corner table"),
    (r"window", "a window table"),
    (r"\bview\b|sea view|sea-facing", "a table with a view"),
    (r"outdoor|outside|terrace|al fresco", "outdoor seating"),
    (r"quiet", "a quiet spot"),
    (r"private (?:room|dining)", "a private room"),
    (r"booth", "a booth"),
]


def _matches(table, text: str) -> list[str]:
    out = []
    for pattern, phrase in table:
        if re.search(pattern, text, re.I) and phrase not in out:
            out.append(phrase)
    return out


def occasion(text: str) -> str | None:
    found = _matches(OCCASIONS, text)
    return found[0] if found else None


def dietary_needs(request_text: str, preferences: list[str]) -> list[str]:
    return _matches(DIETARY, " ".join([request_text, *preferences]))


def seating_wishes(request_text: str, venues: list[str] = ()) -> list[str]:
    for venue in venues:  # "Saffron Terrace" is a name, not a wish for a terrace
        request_text = re.sub(re.escape(venue), " ", request_text, flags=re.I)
    return _matches(SEATING, request_text)


def _when(ticket) -> str:
    return f"{fmt_date(date.fromisoformat(ticket.date))} at {fmt_time(ticket.time)}"


def _booking_line(ticket) -> str:
    return f"table for {ticket.party_size} at {ticket.venue} on {_when(ticket)}"


def job_message(ticket, house: dict, preferences: list[str]) -> str:
    """The first message of a job. Only allow-listed facts, nothing else."""
    lines = [
        f"Booking request {ticket.ticket_id} from {house['booking_name']}.",
        f"Please book a {_booking_line(ticket)}.",
        f"Please hold it under the name {house['booking_name']}.",
    ]
    why = occasion(ticket.request_text)
    if why:
        lines.append(f"Occasion: {why}.")
    diet = dietary_needs(ticket.request_text, preferences)
    if diet:
        lines.append("Dietary needs: " + "; ".join(diet) + ".")
    lines.append(f"Contact for this booking: {house['house_phone']}, {house['house_email']}.")
    lines.append("Please reply on this thread to confirm, or tell us if anything is not possible.")
    return "\n".join(lines)


def chase_message(ticket, house: dict) -> str:
    return (f"Hello, following up on booking request {ticket.ticket_id} "
            f"({_booking_line(ticket)}). Could you let us know if it is booked? "
            f"Thank you, {house['booking_name']}.")


def cancel_message(ticket, house: dict) -> str:
    return (f"Please cancel booking request {ticket.ticket_id} "
            f"({_booking_line(ticket)}). The guest's plans have changed. "
            f"Thank you, {house['booking_name']}.")
