"""House rules 2 and 3: a human approves the first message, and nothing is sent twice."""
from support import ScriptedClient, approve_all, setup

REQUEST = "Table for 4 at Koen, Saturday 8pm please"


def test_nothing_is_sent_before_a_human_approves():
    world, concierge = setup()
    world.member_says("G-105", REQUEST)
    world.advance(60)
    assert world.transport.sent == []
    (proposal,) = concierge.pending_proposals()
    assert concierge.tickets()[0]["status"] == "awaiting_approval"
    assert "Koen" in proposal["outbound_message"] and "Meridian Concierge" in proposal["outbound_message"]


def test_what_was_shown_is_exactly_what_is_sent():
    world, concierge = setup()
    world.member_says("G-105", REQUEST)
    (proposal,) = concierge.pending_proposals()
    approve_all(concierge)
    assert world.transport.sent[0]["text"] == proposal["outbound_message"]


def test_approving_twice_sends_once():
    world, concierge = setup()
    world.member_says("G-105", REQUEST)
    pid = concierge.pending_proposals()[0]["proposal_id"]
    first = concierge.approve(pid, "nisha")
    second = concierge.approve(pid, "rohan")
    assert first["sent_now"] is True and second["sent_now"] is False
    assert len(world.transport.sent) == 1
    assert concierge.pending_proposals() == []


def test_same_whatsapp_message_twice_makes_one_ticket():
    world, concierge = setup()
    world.member_says("G-105", REQUEST, message_id="WA-1")
    world.member_says("G-105", REQUEST, message_id="WA-1")
    assert len(concierge.tickets()) == 1
    assert len(concierge.pending_proposals()) == 1


def test_same_text_with_a_new_message_id_does_not_double_book():
    world, concierge = setup()
    world.member_says("G-105", REQUEST, message_id="WA-1")
    world.member_says("G-105", REQUEST, message_id="WA-2")
    approve_all(concierge)
    approve_all(concierge)
    assert len(concierge.tickets()) == 1
    assert len(world.transport.sent) == 1


def test_model_proposing_twice_in_one_turn_makes_one_proposal():
    world, concierge = setup(quirks={"duplicate_propose"})
    world.member_says("G-105", "bhai Saturday ko The Blue Door mein 3 logon ka table kar do, 9 baje")
    assert len(concierge.pending_proposals()) == 1
    approve_all(concierge)
    assert len(world.transport.sent) == 1


def test_network_timeout_does_not_resend():
    world, concierge = setup(flaky=True)
    world.member_says("G-105", REQUEST)
    result = approve_all(concierge)[0]
    assert result["ok"] is True
    world.advance(15)
    assert len(world.transport.sent) == 1
    assert len(world.bookbot.received) == 1
    assert concierge.tickets()[0]["status"] == "confirmed"


def test_model_repeating_a_follow_up_sends_it_once():
    follow_up = ("message_vendor", {"ticket_id": "T-0001", "vendor_id": "V-BOOKBOT",
                                    "message": "Thanks, please note it is a birthday."})
    turns = [
        [("create_ticket", {"member_id": "M005", "category": "dining", "request_summary": "Koen",
                            "venue": "Koen", "date": "2026-11-07", "time": "20:00", "party_size": 4})],
        [("propose_job", {"ticket_id": "T-0001", "vendor_id": "V-BOOKBOT", "message": "x"})],
        [],
        [follow_up, follow_up],
        [follow_up],
        [],
    ]
    world, concierge = setup(bookbot="silent", client=ScriptedClient(turns))
    world.member_says("G-105", REQUEST)
    approve_all(concierge)
    concierge.on_vendor_reply("V-BOOKBOT", "T-0001", "Hello, which room would you like?", "VR-1")
    assert [m["text"] for m in world.transport.sent].count(follow_up[1]["message"]) == 1


def test_a_duplicate_vendor_reply_is_handled_once():
    world, concierge = setup(bookbot="double")
    world.member_says("G-105", REQUEST)
    approve_all(concierge)
    world.advance(30)
    alerts_before = len(concierge.alerts())
    concierge.on_vendor_reply("V-BOOKBOT", "T-0001", "Small change: moved you to 9:00 pm", "VR-0003")
    concierge.on_vendor_reply("V-BOOKBOT", "T-0001", "Small change: moved you to 9:00 pm", "VR-0003")
    assert len(concierge.alerts()) <= alerts_before + 1


def test_approve_after_cancel_sends_nothing():
    world, concierge = setup()
    world.member_says("G-104", "Please book Mirabelle for Sunday lunch, 1 pm, 6 of us")
    pid = concierge.pending_proposals()[0]["proposal_id"]
    world.advance(2)
    world.member_says("G-104", "Actually cancel that, plans changed. Sorry!")
    result = concierge.approve(pid, "nisha")
    assert result["sent_now"] is False
    world.advance(15)
    assert world.transport.sent == []
    assert concierge.tickets()[0]["status"] == "cancelled"


def test_unknown_proposal_and_missing_approver_are_refused():
    world, concierge = setup()
    world.member_says("G-105", REQUEST)
    pid = concierge.pending_proposals()[0]["proposal_id"]
    assert concierge.approve("P-9999", "nisha")["ok"] is False
    assert concierge.approve(pid, "")["ok"] is False
    assert world.transport.sent == []
