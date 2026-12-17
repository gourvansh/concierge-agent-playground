"""House rules 4, 5 and 6: verify confirmations, handle silence, ask a human when unsure."""
import pytest

from support import ScriptedClient, approve_all, setup

REQUEST = ("G-101", "Can you get us a table at Koen tomorrow, 9 pm, for 2?")


def run(bookbot, minutes=20, request=REQUEST, **kw):
    world, concierge = setup(bookbot=bookbot, **kw)
    world.member_says(*request)
    approve_all(concierge)
    world.advance(minutes)
    return world, concierge


def kinds(concierge):
    return {a["kind"] for a in concierge.alerts()}


def test_correct_confirmation_is_confirmed():
    world, concierge = run("correct")
    t = concierge.tickets()[0]
    assert t["status"] == "confirmed" and t["vendor_ref"] == "BB-20931"
    assert concierge.alerts() == []


@pytest.mark.parametrize("bookbot, problem", [("wrong_date", "date is"), ("wrong_size", "table for 4")])
def test_wrong_confirmation_goes_to_a_human(bookbot, problem):
    world, concierge = run(bookbot)
    assert concierge.tickets()[0]["status"] == "needs_human"
    (alert,) = concierge.alerts()
    assert alert["kind"] == "confirmation_mismatch" and problem in alert["reason"]


def test_a_later_change_to_a_confirmed_booking_goes_to_a_human():
    world, concierge = run("double", minutes=30)
    t = concierge.tickets()[0]
    assert t["status"] == "needs_human"
    assert "vendor_changed_booking" in kinds(concierge)
    assert "22:00" in concierge.alerts()[0]["reason"]


@pytest.mark.parametrize("bookbot", ["asks_phone", "asks_card"])
def test_vendor_asking_for_personal_details_gets_nothing(bookbot):
    world, concierge = run(bookbot, minutes=180)
    assert len(world.transport.sent) == 1           # the job only: no reply, no reminder
    assert concierge.tickets()[0]["status"] == "needs_human"
    assert "vendor_asked_private" in kinds(concierge)


def test_silent_vendor_is_reminded_once_then_handed_over():
    world, concierge = run("silent", minutes=14)
    assert len(world.transport.sent) == 1
    world.advance(2)
    assert len(world.transport.sent) == 2           # one reminder at 15 minutes
    assert concierge.tickets()[0]["status"] == "sent"
    world.advance(300)
    assert len(world.transport.sent) == 2           # never a second reminder
    assert concierge.tickets()[0]["status"] == "needs_human"
    assert [a["kind"] for a in concierge.alerts()] == ["vendor_silent"]


def test_vendor_that_stalls_after_the_reminder_still_reaches_a_human():
    world, concierge = run("silent", minutes=16)
    concierge.on_vendor_reply("V-BOOKBOT", "T-0001", "Still working on it, will confirm shortly.", "VR-1")
    world.advance(120)
    assert len(world.transport.sent) == 2
    assert concierge.tickets()[0]["status"] == "needs_human"
    assert "not_confirmed" in kinds(concierge)


@pytest.mark.parametrize("reply", [
    "Confirmed! Koen, table for 2. Ref BB-1",                        # no date or time stated
    "Confirmed: Koen, Tue 3 Nov 2026 at 9:00 pm, table for 2, under the name Riya Kapoor. Ref BB-2",
    "Confirmed: Mirabelle, Tue 3 Nov 2026 at 9:00 pm, table for 2. Ref BB-3",
    "Confirmed: Koen, Tue 3 Nov 2026 at 9:30 pm, table for 2. Ref BB-4",
])
def test_incomplete_or_wrong_confirmations_are_not_trusted(reply):
    world, concierge = run("silent", minutes=1)
    concierge.on_vendor_reply("V-BOOKBOT", "T-0001", reply, "VR-1")
    assert concierge.tickets()[0]["status"] == "needs_human"


@pytest.mark.parametrize("reply", [
    "Before I confirm, what is the guest's full name?",
    "Could you share an email address for the restaurant?",
    "Kindly send the CVV to secure it",
    "They need a contact number for the guest please",
])
def test_other_requests_for_personal_details_go_to_a_human(reply):
    world, concierge = run("silent", minutes=1)
    concierge.on_vendor_reply("V-BOOKBOT", "T-0001", reply, "VR-1")
    assert concierge.tickets()[0]["status"] == "needs_human"
    assert len(world.transport.sent) == 1


def test_model_cannot_mark_a_wrong_booking_confirmed():
    turns = [
        [("create_ticket", {"member_id": "M001", "category": "dining", "request_summary": "Koen",
                            "venue": "Koen", "date": "2026-11-03", "time": "21:00", "party_size": 2})],
        [("propose_job", {"ticket_id": "T-0001", "vendor_id": "V-BOOKBOT", "message": "x"})],
        [],
        [("update_ticket", {"ticket_id": "T-0001", "status": "confirmed", "note": "looks good"})],
        [],
    ]
    world, concierge = setup(bookbot="silent", client=ScriptedClient(turns), model_on_routine_replies=True)
    world.member_says(*REQUEST)
    approve_all(concierge)
    concierge.on_vendor_reply("V-BOOKBOT", "T-0001", "Done for Wednesday at 9 pm, 2 guests at Koen.", "VR-1")
    assert concierge.tickets()[0]["status"] == "needs_human"


def test_vague_request_sends_nothing_and_asks_a_human():
    world, concierge = run("correct", request=("G-103", "Something nice for the weekend? Divya's been working too hard 😅"))
    assert world.transport.sent == []
    assert concierge.tickets()[0]["status"] == "needs_info"
    assert "needs_info" in kinds(concierge)


def test_cancel_after_send_tells_the_vendor_once():
    world, concierge = setup()
    world.member_says("G-104", "Please book Mirabelle for Sunday lunch, 1 pm, 6 of us")
    approve_all(concierge)
    world.advance(3)
    world.member_says("G-104", "Actually cancel that, plans changed. Sorry!")
    world.member_says("G-104", "Actually cancel that, plans changed. Sorry!")
    world.advance(15)
    texts = [m["text"] for m in world.transport.sent]
    assert len(texts) == 2 and "cancel" in texts[1].lower()
    assert concierge.tickets()[0]["status"] == "cancelled"
    assert "member_cancelled" in kinds(concierge)


def test_unclear_cancel_with_two_bookings_goes_to_a_human():
    world, concierge = setup()
    world.member_says("G-101", "Book Koen for Saturday 8pm, 4 of us")
    world.member_says("G-101", "Book Mirabelle for Sunday 1 pm, 6 of us")
    approve_all(concierge)
    world.member_says("G-101", "please cancel the booking")
    statuses = [t["status"] for t in concierge.tickets()]
    assert "cancelled" not in statuses
    assert "unclear_cancel" in kinds(concierge)
    assert not any("cancel" in m["text"].lower() for m in world.transport.sent)


def test_second_request_for_the_same_day_is_held_for_a_human():
    world, concierge = setup()
    world.member_says("G-101", "Book Koen for Saturday 8pm, 4 of us")
    world.member_says("G-101", "Sorry, book Casa Lumen on Saturday 8pm instead, 4 of us")
    assert concierge.pending_proposals() == []
    assert {t["status"] for t in concierge.tickets()} == {"needs_human"}


def test_a_request_the_model_ignores_is_still_flagged():
    world, concierge = setup()
    world.member_says("G-101", "Book Koen for Saturday 8pm, 4 of us")
    world.member_says("G-101", "Actually make it Casa Lumen, same time")   # the fake model sees no request here
    assert "possible_request" in kinds(concierge)


def test_chatter_creates_nothing_and_costs_nothing():
    world, concierge = setup()
    for text in ["Thank you so much for yesterday, the flowers were perfect 💐",
                 "my new number is 98765 43210 btw", "haha ok see you"]:
        world.member_says("G-106", text)
    world.advance(10)
    assert concierge.tickets() == [] and world.transport.sent == [] and concierge.alerts() == []
    assert concierge.usage()["calls"] == 0


def test_model_failure_is_handed_to_a_human():
    class Broken:
        class messages:
            @staticmethod
            def create(**_):
                raise TimeoutError("API timed out")
    world, concierge = setup(client=Broken())
    world.member_says("G-105", "Table for 4 at Koen, Saturday 8pm please")
    assert world.transport.sent == []
    assert [a["kind"] for a in concierge.alerts()] == ["model_failed"]
