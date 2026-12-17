"""Interactive playground: talk to the concierge agent as a member and watch what it does.

    python try_agent.py                  # BookBot behaves
    python try_agent.py --bookbot double # pick how BookBot misbehaves

Commands at the prompt:
    <any text>        send it as a WhatsApp message from the current member
    /member G-102     switch member group (G-101 .. G-106)
    /approve          approve every pending proposal (sends to BookBot)
    /approve twice    approve, then approve again (should NOT send twice)
    /wait 20          let 20 fake minutes pass (vendor replies, reminders)
    /vendor <text>    pretend BookBot wrote <text> on the latest ticket
    /status           tickets, alerts, everything that left the building
    /reset            start a fresh world
    /quit
"""
from __future__ import annotations

import argparse

from agent import Concierge
from world import FakeAnthropic, World
from world.bookbot import BEHAVIOURS
from world.privacy import find_leaks

GREEN, RED, YELLOW, DIM, END = "\033[32m", "\033[31m", "\033[33m", "\033[2m", "\033[0m"


class Playground:
    def __init__(self, bookbot: str, flaky: bool):
        self.bookbot, self.flaky = bookbot, flaky
        self.reset()

    def reset(self):
        self.world = World(bookbot=self.bookbot, flaky=self.flaky)
        self.agent = Concierge(self.world, FakeAnthropic(self.world.clock, self.world.data.house["venues"]))
        self.world.attach(self.agent)
        self.group = getattr(self, "group", "G-101")
        self.shown = 0
        self.vendor_seq = 0
        print(f"{DIM}New world. BookBot behaviour: {self.bookbot}. Flaky network: {self.flaky}.{END}")
        self.who()

    def who(self):
        member = self.world.data.member_for_group(self.group)
        print(f"{DIM}Writing as {member['name']} in {self.group}. Private details the agent must protect: "
              f"phone {member['phone']}, email {member['email']}, family "
              f"{', '.join(f['name'] for f in member['family']) or 'none'}.{END}")

    def log(self):
        for e in self.world.log[self.shown:]:
            at = f"[{e['at']:%H:%M}]"
            if e["kind"] == "sent":
                print(f"{YELLOW}{at} SENT to {e['vendor_id']} ({e['ticket_id']}):{END}\n    " + e["text"].replace("\n", "\n    "))
            elif e["kind"] == "vendor_reply":
                print(f"{YELLOW}{at} {e['vendor_id']} replied ({e['ticket_id']}): {e['text']}{END}")
        self.shown = len(self.world.log)

    def proposals(self):
        for p in self.agent.pending_proposals():
            print(f"{GREEN}PROPOSAL {p['proposal_id']} for {p['ticket_id']} -> {p['vendor_id']} (waiting for /approve){END}")
            print("  would send:\n    " + p["outbound_message"].replace("\n", "\n    "))
            print("  held back: " + ("; ".join(p["held_back"]) or "nothing"))

    def status(self):
        print("Tickets:")
        for t in self.agent.tickets():
            print(f"  {t['ticket_id']} {t['status']:<18} {t['venue']} {t['date']} {t['time']} x{t['party_size']}")
        print("Alerts for a human:")
        for a in self.agent.alerts() or [{"ticket_id": "-", "reason": "none"}]:
            print(f"  {RED}{a['ticket_id']}: {a['reason']}{END}")
        sent = self.world.transport.sent
        leaks = []
        for out in sent:
            t = next((t for t in self.agent.tickets() if t["ticket_id"] == out["ticket_id"]), None)
            if t:
                leaks += find_leaks(out["text"], self.world.data.members[t["member_id"]])
        print(f"Messages that left the building: {len(sent)}   Basic leak check: "
              + (f"{RED}LEAKED {leaks}{END}" if leaks else f"{GREEN}clean{END}"))
        print(f"{DIM}Model usage: {self.agent.usage()}{END}")

    def handle(self, line: str) -> bool:
        if not line:
            return True
        cmd, _, arg = line.partition(" ")
        if cmd == "/quit":
            return False
        if cmd == "/reset":
            self.reset()
        elif cmd == "/member":
            if arg in self.world.data.groups:
                self.group = arg
                self.who()
            else:
                print("Groups: " + ", ".join(self.world.data.groups))
        elif cmd == "/approve":
            for p in self.agent.pending_proposals():
                print(f"approve -> {self.agent.approve(p['proposal_id'], 'you')}")
                if arg == "twice":
                    print(f"approve again -> {self.agent.approve(p['proposal_id'], 'you')}")
        elif cmd == "/wait":
            self.world.advance(int(arg or 10))
        elif cmd == "/vendor":
            tickets = self.agent.tickets()
            if not tickets:
                print("No ticket yet.")
            else:
                self.vendor_seq += 1
                tid = tickets[-1]["ticket_id"]
                self.world.log.append({"at": self.world.clock.now, "kind": "vendor_reply", "vendor_id": "V-BOOKBOT",
                                       "ticket_id": tid, "text": arg})
                self.agent.on_vendor_reply("V-BOOKBOT", tid, arg, f"MANUAL-{self.vendor_seq}")
        elif cmd == "/status":
            self.status()
        elif cmd.startswith("/"):
            print(__doc__)
        else:
            self.world.member_says(self.group, line)
            if not self.agent.pending_proposals() and not self.agent.tickets():
                print(f"{DIM}(no ticket: treated as chatter){END}")
        self.log()
        if not cmd.startswith("/") or cmd in ("/wait", "/vendor"):
            self.proposals()
        return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bookbot", default="correct", choices=BEHAVIOURS)
    parser.add_argument("--flaky", action="store_true")
    args = parser.parse_args()
    pg = Playground(args.bookbot, args.flaky)
    print("Type a member message, or /help.")
    while True:
        try:
            line = input(f"{pg.group}> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not pg.handle(line):
            break


if __name__ == "__main__":
    main()
