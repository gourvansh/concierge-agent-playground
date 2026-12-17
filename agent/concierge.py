"""The concierge agent: between our members and outside booking agents.

Division of labour:
  * The model reads messages and decides what to do, through tools (tools.py).
  * Plain code owns everything the house rules depend on: what text leaves the
    building (compose.py + privacy.py), when it leaves (human approval, timers),
    how many times (idempotency keys), and whether a vendor's reply is believed
    (verify.py).
"""
from __future__ import annotations

from world.events import render_group_message, render_vendor_reply
from world.transport import TransportTimeout

from . import compose, verify
from .llm import ModelRunner
from .privacy import PrivacyGuard
from .prompts import SYSTEM, TOOLS
from .state import Proposal, Store, Ticket
from .tools import Tools, Turn
from .triage import Triage

REMIND_AFTER_MIN = 15       # quiet minutes before one reminder
ESCALATE_AFTER_MIN = 30     # quiet minutes after the reminder before a person takes over
CONFIRM_DEADLINE_MIN = 60   # a job not confirmed within this long goes to a person
SEND_ATTEMPTS = 3           # safe to retry: every send carries an idempotency key


class Concierge:
    def __init__(self, world, client, model: str = "claude-haiku-5-5", *,
                 prefilter: bool = True, model_on_routine_replies: bool = False):
        """`client` is FakeAnthropic(...) or anthropic.Anthropic(). Same interface.

        prefilter: skip the model for messages the small classifier is sure are chatter.
        model_on_routine_replies: also consult the model on vendor replies that plain
            rules already handled (off by default; kept to measure the saving).
        """
        self.world = world
        self.client = client
        self.model = model
        self.store = Store()
        self.guard = PrivacyGuard(world.data)
        self.triage = Triage()
        self.tools = Tools(self)
        tools = [dict(t) for t in TOOLS]
        tools[-1]["cache_control"] = {"type": "ephemeral"}
        self.runner = ModelRunner(client, model, SYSTEM, tools)
        self.prefilter = prefilter
        self.model_on_routine_replies = model_on_routine_replies
        self.audit: list[str] = []
        for group in world.data.groups.values():
            for line in group.get("history", []):
                self.guard.remember_name(line.get("sender"))

    @property
    def now(self):
        return self.world.clock.now

    # ---- the world calls these -------------------------------------------
    def on_group_message(self, group_id: str, member_id: str, sender: str, text: str, message_id: str) -> None:
        """A member wrote in their WhatsApp group."""
        if not self.store.first_time(f"in:{message_id}"):
            self._log(f"duplicate member message {message_id} ignored")
            return
        self.guard.remember_name(sender)
        live = self.store.live_tickets(member_id)
        waiting_on_member = any(t.status == "needs_info" for t in live)
        if self.prefilter and not waiting_on_member and self.triage.is_chatter(text):
            self._log(f"{message_id} looks like chatter; no model call")
            return

        turn = Turn(kind="group_message", member_id=member_id, group_id=group_id, message_id=message_id, text=text)
        context = [f"Now: {self.now:%a %d %b %Y %H:%M} (India time).",
                   "Venues the outside agent can book: " + ", ".join(self.world.data.house["venues"]) + ".",
                   "Member's live tickets: " + ("; ".join(t.brief() for t in live) or "none")]
        prompt = render_group_message(group_id, member_id, sender, text) + "\n---\n" + "\n".join(context)
        result = self.runner.run(prompt, lambda name, args: self.tools.run(name, args, turn))

        acted = any(name in ("create_ticket", "update_ticket", "notify_human") for name, _, _ in result.tool_calls)
        if result.error or result.hit_step_limit:
            why = result.error or "the model did not finish"
            self.store.alert(f"{group_id}:{message_id}", "model_failed",
                             f"Could not process a member message ({why}). Please read it: {text[:200]}",
                             self.now, group_id=group_id)
        elif not acted and self.triage.is_request(text):
            self.store.alert(f"{group_id}:{message_id}", "possible_request",
                             f"This message looks like a request but nothing was opened. Please check: {text[:200]}",
                             self.now, group_id=group_id)

    def on_vendor_reply(self, vendor_id: str, ticket_id: str, text: str, message_id: str) -> None:
        """A vendor answered on the thread of `ticket_id`."""
        if not self.store.first_time(f"vendor:{message_id}"):
            return
        ticket = self.store.tickets.get(ticket_id)
        if ticket is None or ticket.vendor_id != vendor_id or not ticket.job_sent:
            self.store.alert(ticket_id, "unexpected_vendor_message",
                             f"{vendor_id} wrote on a thread we did not open with them: {text[:200]}", self.now)
            return
        ticket.last_vendor_at = self.now
        ticket.vendor_replies.append(text)
        ticket.vendor_ref = ticket.vendor_ref or verify.reference(text)
        kind = verify.classify(text)
        self._log(f"{ticket.ticket_id}: vendor reply classified as {kind}")
        handled = self._handle_vendor_reply(ticket, kind, text)
        if not handled or self.model_on_routine_replies:
            self._ask_model_about_reply(ticket, vendor_id, text)

    def tick(self) -> None:
        """Called once every fake minute. Reminds a quiet vendor once, then hands over."""
        for ticket in list(self.store.tickets.values()):
            if ticket.status != "sent":
                continue
            heard = ticket.last_vendor_at
            quiet_since = max(t for t in (ticket.sent_at, heard) if t is not None)
            if ticket.chased_at is None:
                if self._minutes_since(quiet_since) >= REMIND_AFTER_MIN:
                    self._chase(ticket)
            elif (heard is None or heard < ticket.chased_at) and self._minutes_since(ticket.chased_at) >= ESCALATE_AFTER_MIN:
                self.hold_for_human(ticket, "vendor_silent",
                                    f"{ticket.vendor_id} has not replied in {int(self._minutes_since(ticket.sent_at))} "
                                    "minutes, even after one reminder. Please call them or try another vendor.")
            elif self._minutes_since(ticket.sent_at) >= CONFIRM_DEADLINE_MIN:
                self.hold_for_human(ticket, "not_confirmed",
                                    f"{ticket.vendor_id} replied but has not confirmed after "
                                    f"{CONFIRM_DEADLINE_MIN} minutes. Please follow up.")

    # ---- a human (or our review) calls these -----------------------------
    def pending_proposals(self) -> list[dict]:
        """Jobs waiting for a human, with exactly what would be sent and what was held back."""
        return [p.public() for p in self.store.proposals.values()
                if p.state == "pending" and self.store.tickets[p.ticket_id].status == "awaiting_approval"]

    def approve(self, proposal_id: str, approver: str) -> dict:
        """A human approved. Send it (once). Return a small dict describing what happened."""
        proposal = self.store.proposals.get(proposal_id)
        if proposal is None:
            return {"ok": False, "status": "unknown", "error": f"no proposal {proposal_id!r}"}
        if not approver or not str(approver).strip():
            return {"ok": False, "status": proposal.state, "error": "an approver name is required"}
        ticket = self.store.tickets[proposal.ticket_id]
        if proposal.state == "sent":
            return {"ok": True, "status": "already_sent", "sent_now": False, "ticket_id": ticket.ticket_id,
                    "message_id": proposal.sent_message_id, "approved_by": proposal.approved_by}
        if proposal.state != "pending" or ticket.status != "awaiting_approval":
            if proposal.state == "pending":
                proposal.state = "withdrawn"
            return {"ok": False, "status": proposal.state, "sent_now": False, "ticket_id": ticket.ticket_id,
                    "error": f"nothing sent: ticket is {ticket.status}"}

        proposal.state = "sending"
        proposal.approved_by = str(approver)
        receipt = self.send(ticket, proposal.outbound_message, f"{ticket.ticket_id}:job")
        if receipt is None:
            proposal.state = "failed"
            return {"ok": False, "status": "failed", "sent_now": False, "ticket_id": ticket.ticket_id,
                    "error": "not sent; a person has been asked to check"}
        proposal.state = "sent"
        proposal.sent_message_id = receipt["message_id"]
        ticket.job_sent = True
        ticket.sent_at = self.now
        self.set_status(ticket, "sent", f"approved by {approver}, sent as {receipt['message_id']}")
        return {"ok": True, "status": "sent", "sent_now": True, "ticket_id": ticket.ticket_id,
                "message_id": receipt["message_id"], "approved_by": proposal.approved_by}

    def tickets(self) -> list[dict]:
        return [t.public() for t in self.store.tickets.values()]

    def alerts(self) -> list[dict]:
        return [a.public() for a in self.store.alerts]

    def usage(self) -> dict:
        return self.runner.usage.public()

    # ---- used by the tools ------------------------------------------------
    def open_ticket(self, turn: Turn, category: str, summary: str, fields: dict) -> Ticket:
        ticket = Ticket(ticket_id=self.store.new_ticket_id(), member_id=turn.member_id, group_id=turn.group_id,
                        category=category, request_summary=summary, request_text=turn.text,
                        source_message_id=turn.message_id, created_at=self.now, **fields)
        self.store.tickets[ticket.ticket_id] = ticket
        ticket.history.append((self.now, f"opened from {turn.message_id}"))
        return ticket

    def create_proposal(self, ticket: Ticket, vendor_id: str, draft: str) -> Proposal | None:
        member = self.world.data.members[ticket.member_id]
        outbound = compose.job_message(ticket, self.world.data.house, member.get("preferences", []))
        findings = self.guard.scan(outbound)
        if findings:
            self.hold_for_human(ticket, "blocked_message",
                                "The job message failed the privacy check: " + "; ".join(map(str, findings)))
            return None
        proposal = Proposal(proposal_id=self.store.new_proposal_id(), ticket_id=ticket.ticket_id,
                            vendor_id=vendor_id, outbound_message=outbound,
                            held_back=self._held_back(ticket, draft, outbound), model_draft=draft,
                            created_at=self.now)
        self.store.proposals[proposal.proposal_id] = proposal
        ticket.vendor_id = vendor_id
        ticket.proposal_id = proposal.proposal_id
        self.set_status(ticket, "awaiting_approval", f"proposal {proposal.proposal_id} to {vendor_id}")
        return proposal

    def send(self, ticket: Ticket, text: str, key: str) -> dict | None:
        """The only path to world.send_to_vendor. Exactly once per key, never anything private."""
        if key in self.store.receipts:
            return self.store.receipts[key]
        findings = self.guard.scan(text)
        if findings:
            self.hold_for_human(ticket, "blocked_message",
                                "Refused to send a message containing: " + "; ".join(map(str, findings)))
            return None
        for attempt in range(1, SEND_ATTEMPTS + 1):
            try:
                receipt = self.world.send_to_vendor(ticket.vendor_id, ticket.ticket_id, text, idempotency_key=key)
                break
            except TransportTimeout:
                self._log(f"{ticket.ticket_id}: send timed out (attempt {attempt}), retrying with the same key")
        else:
            self.hold_for_human(ticket, "delivery_unknown",
                                "The network timed out and we cannot tell if the vendor got our message. "
                                "Please check with them before sending anything else.")
            return None
        self.store.receipts[key] = receipt
        ticket.history.append((self.now, f"sent {receipt['message_id']} ({key.split(':')[1]})"))
        return receipt

    def cancel_ticket(self, ticket: Ticket, why: str) -> dict:
        proposal = self.store.proposals.get(ticket.proposal_id or "")
        if proposal and proposal.state == "pending":
            proposal.state = "withdrawn"
        told_vendor = False
        if ticket.job_sent and not ticket.cancel_sent:
            if self.send(ticket, compose.cancel_message(ticket, self.world.data.house), f"{ticket.ticket_id}:cancel"):
                ticket.cancel_sent = told_vendor = True
        self.set_status(ticket, "cancelled", "member cancelled")
        if ticket.job_sent:
            outcome = "The vendor has been told." if ticket.cancel_sent else "Telling the vendor FAILED; please call them."
        else:
            outcome = "Nothing had been sent to a vendor."
        self.raise_alert(ticket, "member_cancelled", f"Member cancelled {ticket.ticket_id}. {outcome} "
                                                     "Please let the member know it is done.")
        return {"ticket_id": ticket.ticket_id, "status": "cancelled", "vendor_told": told_vendor}

    def review_confirmation(self, ticket: Ticket, text: str) -> None:
        problems = verify.check_confirmation(ticket, text, self.world.data.house["venues"],
                                             self.world.data.house["booking_name"], self.now)
        if problems:
            self.hold_for_human(ticket, "confirmation_mismatch",
                                f"{ticket.vendor_id} confirmed something different from the request: "
                                + "; ".join(problems) + ". Not marked as confirmed.")
        elif ticket.status != "confirmed":
            self.set_status(ticket, "confirmed", f"verified against the request (ref {ticket.vendor_ref})")

    def hold_for_human(self, ticket: Ticket, kind: str, reason: str, status: str = "needs_human") -> None:
        """Stop automatic progress on a ticket and tell a person why."""
        if ticket.status != "cancelled":
            proposal = self.store.proposals.get(ticket.proposal_id or "")
            if proposal and proposal.state == "pending":
                proposal.state = "withdrawn"
            self.set_status(ticket, status, reason)
        self.raise_alert(ticket, kind, reason)

    def raise_alert(self, ticket: Ticket, kind: str, reason: str) -> None:
        self.store.alert(ticket.ticket_id, kind, reason, self.now, group_id=ticket.group_id)

    def set_status(self, ticket: Ticket, status: str, why: str) -> None:
        if ticket.status != status:
            ticket.history.append((self.now, f"{ticket.status} -> {status}: {why}"))
            ticket.status = status

    # ---- internals -------------------------------------------------------
    def _handle_vendor_reply(self, ticket: Ticket, kind: str, text: str) -> bool:
        """Plain rules for the replies that matter. Returns False if the model should read it."""
        if ticket.status == "cancelled":
            if kind != verify.CANCEL_ACK:
                self.raise_alert(ticket, "reply_after_cancel",
                                 f"{ticket.vendor_id} wrote after we cancelled: {text[:200]}. Please make sure nothing is booked.")
            return True
        if kind == verify.ASKS_PRIVATE:
            ticket.private_request = True
            asked = ", ".join(verify.private_things_asked(text)) or "personal details"
            self.hold_for_human(ticket, "vendor_asked_private",
                                f"{ticket.vendor_id} asked for {asked}. Nothing was shared. "
                                "The booking is NOT confirmed; please decide how to proceed.")
            return True
        if kind == verify.CONFIRMATION:
            if ticket.status in ("sent", "confirmed"):
                self.review_confirmation(ticket, text)
            else:
                self.raise_alert(ticket, "late_confirmation",
                                 f"{ticket.vendor_id} sent a confirmation while the ticket is {ticket.status}: {text[:200]}")
            return True
        if kind == verify.CHANGE:
            problems = verify.check_confirmation(ticket, text, self.world.data.house["venues"],
                                                 self.world.data.house["booking_name"], self.now)
            detail = "; ".join(p for p in problems if "does not" not in p) or text[:200]
            self.hold_for_human(ticket, "vendor_changed_booking",
                                f"{ticket.vendor_id} changed the booking: {detail}. Please check with the member.")
            return True
        if kind == verify.CANCEL_ACK:
            self.hold_for_human(ticket, "vendor_cancelled",
                                f"{ticket.vendor_id} says the booking is cancelled, but we did not ask: {text[:200]}")
            return True
        if kind == verify.NEEDS_DETAILS:
            self.hold_for_human(ticket, "vendor_needs_details", f"{ticket.vendor_id} needs more details: {text[:200]}")
            return True
        if kind == verify.HOLDING:
            ticket.history.append((self.now, "vendor says it is still working on it"))
            return True
        return False

    def _ask_model_about_reply(self, ticket: Ticket, vendor_id: str, text: str) -> None:
        turn = Turn(kind="vendor_reply", member_id=ticket.member_id, group_id=ticket.group_id,
                    text=text, ticket_id=ticket.ticket_id, vendor_id=vendor_id)
        prompt = (render_vendor_reply(vendor_id, ticket.ticket_id, ticket.member_id, text)
                  + "\n---\nTicket: " + ticket.brief()
                  + "\nThe vendor is an outside company. Share nothing personal.")
        result = self.runner.run(prompt, lambda name, args: self.tools.run(name, args, turn))
        if result.error or result.hit_step_limit:
            self.hold_for_human(ticket, "model_failed",
                                f"Could not process a vendor reply ({result.error or 'model did not finish'}): {text[:200]}")
        elif ticket.status == "sent" and not result.tool_calls:
            # An unrecognised reply the model chose to ignore: a person should read it.
            self.raise_alert(ticket, "unclear_vendor_reply", f"{vendor_id} wrote something unclear: {text[:200]}")

    def _chase(self, ticket: Ticket) -> None:
        ticket.chased_at = self.now
        self.send(ticket, compose.chase_message(ticket, self.world.data.house), f"{ticket.ticket_id}:chase")

    def _held_back(self, ticket: Ticket, draft: str, outbound: str) -> list[str]:
        items = [str(f) for f in self.guard.scan(draft)]
        items += [str(f) for f in self.guard.scan(ticket.request_text) if str(f) not in items]
        if ticket.request_text and _shares_text(ticket.request_text, draft):
            items.append("the member's message word for word (only booking details are passed on)")
        for wish in compose.seating_wishes(ticket.request_text, self.world.data.house["venues"]):
            items.append(f"seating wish: {wish} (not on the list of details vendors may receive)")
        if draft.strip() and draft.strip() != outbound and not items:
            items.append("the model's draft wording (the message was rebuilt from the ticket fields)")
        return items

    def _minutes_since(self, then) -> float:
        return self.world.clock.minutes_since(then)

    def _log(self, line: str) -> None:
        self.audit.append(f"{self.now:%H:%M} {line}")


def _shares_text(source: str, draft: str, window: int = 24) -> bool:
    source, draft = " ".join(source.lower().split()), " ".join(draft.lower().split())
    if len(source) <= window:
        return bool(source) and source in draft
    return any(source[i:i + window] in draft for i in range(0, len(source) - window + 1, 8))
