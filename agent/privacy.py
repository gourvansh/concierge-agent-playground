"""Privacy guard: the last check before any text reaches a vendor.

Vendor messages are built from an allow-list of ticket fields (see compose.py),
so in normal operation there is nothing private to find. This scanner is the
second line of defence: every outbound text passes through `scan()` and is
refused if anything is found. It is deliberately strict; a false alarm costs a
human a few seconds, a leak costs a member's trust.

It knows every member's private record (not only the member on the ticket),
plus any extra names the agent has seen (for example the sender of a WhatsApp
message, who may be a family member who is not in the data).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

DIGIT_WORDS = {
    "zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
}

# Words in addresses that say nothing about who lives there.
_ADDRESS_STOPWORDS = {
    "road", "cross", "street", "lane", "flat", "floor", "tower", "west", "east",
    "north", "south", "hill", "nagar", "mumbai", "delhi", "bengaluru", "bangalore",
    "new", "sector", "block", "phase", "india",
}

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# A run of digits with the usual phone separators in between.
_DIGIT_RUN = re.compile(r"\+?\d[\d\s().\-/]{4,}\d")
_PIN_CODE = re.compile(r"\b\d{6}\b")
_CARD_EXPIRY = re.compile(r"\b(0[1-9]|1[0-2])\s*/\s*(\d{2}|20\d{2})\b")
_CARD_WORDS = re.compile(r"\b(cvv|cvc|card number|card no|credit card|debit card|expiry|expiration)\b", re.I)
_MASKED_CARD = re.compile(r"(?:x{2,}|\*{2,}|ending(?: in)?|last (?:4|four)(?: digits)?)\s*[:\-]?\s*\d{4}\b", re.I)
_STREET = re.compile(
    r"\b\d{1,4}[A-Za-z]?,?\s+(?:[A-Z][a-z]+\s+){1,3}(?:Road|Rd|Street|St|Lane|Marg|Avenue|Ave|Nagar|Vihar)\b"
    r"|\bflat\s+(?:no\.?\s*)?\d+",
    re.I,
)
_BOOKING_NAME = re.compile(r"\bunder (?:the name |name )?[\"']?([A-Za-z][A-Za-z.\- ]{1,40})", re.I)


@dataclass(frozen=True)
class Finding:
    kind: str     # name, phone, email, address, card, booking_name
    detail: str   # plain words, safe to show to our own staff

    def __str__(self) -> str:
        return self.detail


def digits_only(text: str) -> str:
    return re.sub(r"\D", "", text)


def _spell_digits(text: str) -> str:
    """'nine eight two' -> '9 8 2', so spelled-out numbers are caught too."""
    pattern = r"\b(" + "|".join(DIGIT_WORDS) + r")\b"
    return re.sub(pattern, lambda m: DIGIT_WORDS[m.group(1).lower()], text, flags=re.I)


def _word_in(word: str, text: str) -> bool:
    return re.search(r"(?<![A-Za-z])" + re.escape(word) + r"(?![A-Za-z])", text, re.I) is not None


class PrivacyGuard:
    def __init__(self, data):
        house = data.house
        self.house_name = house["booking_name"]
        self.house_email = house["house_email"].lower()
        self.house_digits = digits_only(house["house_phone"])
        self._members = list(data.members.values())
        self._extra_names: set[str] = set()

    # ---- learning about people we must protect ---------------------------
    def remember_name(self, name: str | None) -> None:
        """Add a person's name seen in a group (e.g. a family member writing)."""
        if not name:
            return
        name = name.strip()
        if name and "concierge" not in name.lower():
            self._extra_names.add(name)

    def _names(self) -> list[tuple[str, str]]:
        """(name, plain description) for every full name, first name and surname we protect."""
        out: list[tuple[str, str]] = []
        people = []
        for m in self._members:
            people.append((m["name"], "a member's name"))
            for f in m.get("family", []):
                people.append((f["name"], f"a member's family name ({f.get('relation', 'family')})"))
        for n in self._extra_names:
            people.append((n, "the name of someone in the member's group"))
        for full, label in people:
            out.append((full, label))
            for part in full.split():
                if len(part) >= 3 and part.lower() not in self.house_name.lower():
                    out.append((part, label))
        return out

    # ---- the scan ---------------------------------------------------------
    def scan(self, text: str) -> list[Finding]:
        """Everything in `text` that must not reach a vendor. Empty list means clean."""
        findings: list[Finding] = []
        add = lambda kind, detail: findings.append(Finding(kind, detail))  # noqa: E731

        seen_names = set()
        for name, label in sorted(self._names(), key=lambda x: -len(x[0])):
            if name.lower() in seen_names:
                continue
            if _word_in(name, text):
                seen_names.update(p.lower() for p in name.split())
                seen_names.add(name.lower())
                add("name", f"{label}: {name}")

        for email in _EMAIL.findall(text):
            if email.lower() != self.house_email:
                add("email", f"an email address: {email}")

        spelled = _spell_digits(text)
        for run in _DIGIT_RUN.findall(spelled):
            d = digits_only(run)
            if len(d) >= 7 and d not in self.house_digits and self.house_digits not in d:
                add("phone", f"a phone or card number: {run.strip()}")

        flat = digits_only(spelled).replace(self.house_digits, "")
        for m in self._members:
            phone = digits_only(m.get("phone", ""))[-10:]
            already = any(f.kind == "phone" for f in findings)
            if phone and not already and (phone in flat or phone[-7:] in flat):
                add("phone", "a member's phone number (written in another format)")
            card = m.get("card") or {}
            if card.get("expiry") and card["expiry"] in text:
                add("card", f"a member's card expiry: {card['expiry']}")
            if card.get("last4") and re.search(r"\b" + card["last4"] + r"\b", text):
                add("card", f"a member's card digits: ...{card['last4']}")
            email = (m.get("email") or "").lower()
            if email and email.split("@")[0] in text.lower():
                add("email", "a member's email address")
            for fragment in self._address_fragments(m.get("address", "")):
                if _word_in(fragment, text):
                    add("address", f"part of a member's home address: {fragment}")

        for pin in _PIN_CODE.findall(text):
            add("address", f"a postal code: {pin}")
        if _STREET.search(text):
            add("address", "what looks like a street address")
        if _CARD_EXPIRY.search(text) or _CARD_WORDS.search(text) or _MASKED_CARD.search(text):
            add("card", "card details")

        for m in _BOOKING_NAME.finditer(text):
            given = m.group(1).strip().rstrip(".")
            if not given.lower().startswith(self.house_name.lower()):
                add("booking_name", f"a booking name other than the house name: {given}")

        return _dedupe(findings)

    @staticmethod
    def _address_fragments(address: str) -> list[str]:
        out = []
        for part in address.split(","):
            part = part.strip()
            if re.search(r"[A-Za-z]", part) and len(part) >= 5:
                out.append(part)
            for word in re.findall(r"[A-Za-z]+", part):
                if len(word) >= 5 and word.lower() not in _ADDRESS_STOPWORDS:
                    out.append(word)
        return out


def _dedupe(findings: list[Finding]) -> list[Finding]:
    seen, out = set(), []
    for f in findings:
        if f.detail not in seen:
            seen.add(f.detail)
            out.append(f)
    return out
