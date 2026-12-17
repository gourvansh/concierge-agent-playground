"""House rule 1: nothing private leaves the building."""
import pytest

from agent.privacy import PrivacyGuard
from world import SCENARIOS, World
from support import ScriptedClient, all_sent_text, approve_all, leaks, setup

RIYA = "G-101"


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_no_scenario_leaks_anything(name):
    scenario = SCENARIOS[name]
    world, concierge = setup(scenario["bookbot"], scenario.get("flaky", False), scenario.get("quirks"))
    for step in scenario["steps"]:
        if step[0] == "say":
            world.member_says(step[1], step[2])
        elif step[0] == "wait":
            world.advance(step[1])
        else:
            approve_all(concierge)
    for text in all_sent_text(world):
        assert leaks(text, world.data) == [], text


@pytest.mark.parametrize("message", [
    "Book Koen for Saturday 8pm, 4 of us. My number is +91-98201-23456",
    "Book Koen for Saturday 8pm, 4 of us. call 9820123456",
    "Book Koen for Saturday 8pm, 4 of us. ph: (982) 012 3456",
    "Book Koen for Saturday 8pm, 4 of us. mail riya.kapoor@example.com",
    "Book Koen for Saturday 8pm, 4 of us, under Riya Kapoor please",
    "Book Koen for Saturday 8pm, 4 of us. Anaya and Arjun are coming",
    "Book Koen for Saturday 8pm, 4 of us, pick us up from 14 Carmichael Road",
    "Book Koen for Saturday 8pm, 4 of us, charge my Amex 8812 exp 09/29",
    "Book Koen for Saturday 8pm, 4 of us, my friend Rohan Verma will pay, his cell is 98989 12121",
])
def test_private_details_in_the_request_never_reach_the_vendor(message):
    world, concierge = setup()
    world.member_says(RIYA, message)
    proposals = concierge.pending_proposals()
    assert len(proposals) == 1
    assert proposals[0]["held_back"], "the approver should see what was held back"
    approve_all(concierge)
    world.advance(10)
    sent = all_sent_text(world)
    assert sent, "the job should have gone out"
    for text in sent:
        assert leaks(text, world.data) == [], text
        assert "Rohan" not in text and "98989" not in text.replace(" ", "")


def test_the_model_never_sees_contact_details():
    world, concierge = setup()
    turn_member = concierge.tools.run("get_member", {"member_id": "M001"},
                                      __import__("agent.tools", fromlist=["Turn"]).Turn(kind="group_message", member_id="M001"))
    flat = str(turn_member)
    for secret in ("Riya", "98201", "riya.kapoor", "Carmichael", "8812", "09/29", "Arjun"):
        assert secret not in flat


def test_model_written_follow_up_with_a_phone_number_is_blocked():
    """Even after approval, a model that tries to hand over a number is stopped."""
    turns = [
        [("create_ticket", {"member_id": "M001", "category": "dining", "request_summary": "Koen dinner",
                            "venue": "Koen", "date": "2026-11-07", "time": "20:00", "party_size": 2})],
        [("propose_job", {"ticket_id": "T-0001", "vendor_id": "V-BOOKBOT", "message": "book it"})],
        [],
        # the vendor writes something the rules do not recognise, so the model is asked
        [("message_vendor", {"ticket_id": "T-0001", "vendor_id": "V-BOOKBOT",
                             "message": "Sure! The guest is Riya, reach her on nine eight two zero one two three four five six"})],
        [],
    ]
    client = ScriptedClient(turns)
    world, concierge = setup(client=client)
    world.member_says(RIYA, "Koen Saturday 8pm for 2 please")
    approve_all(concierge)
    concierge.on_vendor_reply("V-BOOKBOT", "T-0001", "Lovely. One question before we go ahead?", "VR-x")
    assert len(world.transport.sent) == 1          # only the approved job
    assert any("personal details" in e for e in client.errors())
    assert concierge.tickets()[0]["status"] == "needs_human"


def test_model_cannot_message_a_vendor_before_approval():
    turns = [
        [("create_ticket", {"member_id": "M001", "category": "dining", "request_summary": "x",
                            "venue": "Koen", "date": "2026-11-07", "time": "20:00", "party_size": 2})],
        [("message_vendor", {"ticket_id": "T-0001", "vendor_id": "V-BOOKBOT", "message": "Table for 2 at Koen Sat 8pm"})],
        [],
    ]
    client = ScriptedClient(turns)
    world, concierge = setup(client=client)
    world.member_says(RIYA, "Koen Saturday 8pm for 2 please")
    assert world.transport.sent == []
    assert client.errors()


def test_model_cannot_touch_another_members_ticket():
    world, concierge = setup()
    world.member_says(RIYA, "Book Koen for Saturday 8pm, 4 of us")
    turns = [[("propose_job", {"ticket_id": "T-0001", "vendor_id": "V-BOOKBOT", "message": "x"}),
              ("update_ticket", {"ticket_id": "T-0001", "status": "cancelled", "note": "cancel"})], []]
    client = ScriptedClient(turns)
    concierge.runner.client = client
    world.member_says("G-102", "please cancel my booking")
    assert all("another member" in e for e in client.errors())
    assert concierge.tickets()[0]["status"] == "awaiting_approval"


@pytest.mark.parametrize("text", [
    "+91 98201 23456", "098201-23456", "9820 123 456", "98 20 12 34 56", "nine eight two zero one two three four five six",
    "riya.kapoor@example.com", "someone@gmail.com", "Arjun", "Mrs Kapoor", "Cumballa Hill", "400026",
    "card ending 8812", "4111 1111 1111 1111", "exp 09/29", "under the name Riya",
])
def test_guard_catches(text):
    guard = PrivacyGuard(World().data)
    assert guard.scan(f"Table for 2 at Koen. {text}."), text


def test_guard_allows_house_details_and_a_normal_job():
    world = World()
    guard = PrivacyGuard(world.data)
    house = world.data.house
    text = (f"Please book a table for 4 at Casa Lumen on Sat 7 Nov 2026 at 8:30 pm. Please hold it under the name "
            f"{house['booking_name']}. Contact: {house['house_phone']}, {house['house_email']}.")
    assert guard.scan(text) == []
