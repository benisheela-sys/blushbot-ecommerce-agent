from concurrent.futures import ThreadPoolExecutor

import pytest

from Backend import crew, db, tools as t
from conftest import EMAIL, PHONE


def escalate_tool(session):
    return next(x for x in crew.build_tools(session)[1] if x.name == "escalate_complaint")


@pytest.mark.parametrize("contact", ["", None, "Not provided", "12345", "support@store.test", " SUPPORT@store.test "])
def test_ticket_needs_a_real_customer_contact(contact, outbox, query):
    assert t.escalate_complaint("x", customer_email=contact) == t.CONTACT_NEEDED
    assert not outbox and not query("SELECT * FROM support_tickets")


def test_ticket_is_kept_when_email_fails(monkeypatch, query):
    def boom(**kwargs):
        raise OSError("smtp down")

    monkeypatch.setattr(t, "_send_email", boom)
    assert "has been saved" in t.escalate_complaint("jar broken", customer_email=EMAIL)
    row = query("SELECT * FROM support_tickets")[0]
    assert (row["issue_summary"], row["email_sent"]) == ("jar broken", 0)


def test_ticket_records_delivery_and_order_details(outbox, place_order, query):
    oid = place_order()
    outbox.clear()
    t.escalate_complaint("damaged", oid, PHONE)
    row = query("SELECT * FROM support_tickets")[0]
    assert (row["order_id"], row["customer_contact"], row["email_sent"]) == (oid, EMAIL, 1)
    assert outbox[0]["to_email"] == "support@store.test" and oid in outbox[0]["body"]


def test_ticket_for_someone_elses_order_is_refused(outbox, place_order, query):
    oid = place_order()
    reply = t.escalate_complaint("damaged", oid, "stranger@example.com")
    assert t.ORDER_NOT_VERIFIED in reply and EMAIL not in reply
    assert not query("SELECT * FROM support_tickets")


def test_guessed_contact_is_refused_when_customer_typed_none(outbox):
    db.save_history("s", "USER", "I have a complaint")
    assert escalate_tool("s").run(issue_summary="x", contact="guess@example.com") == t.CONTACT_NEEDED


def test_guessed_contact_is_replaced_by_the_one_typed(outbox, query):
    db.save_history("s", "USER", "complaint, call me on 98765 43210")
    escalate_tool("s").run(issue_summary="x", contact="guess@example.com")
    assert query("SELECT customer_contact FROM support_tickets")[0][0] == "98765 43210"


@pytest.mark.parametrize("text,expected", [
    ("return ORD-123456 please, phone 9876543210", "9876543210"),
    ("mail a@b.com.", "a@b.com"),
    ("a@b.com or +91 98765 43210", "+91 98765 43210"),
    ("order 12345678901234", ""),
    ("mail support@store.test", ""),
])
def test_find_contact(text, expected):
    assert t.find_contact(text) == expected


def test_reply_always_includes_the_ticket_id(monkeypatch, outbox, query):
    class ForgetfulCrew:
        def __init__(self, agents, **kwargs):
            self.support = agents[1]

        def kickoff(self):
            tool = next(x for x in self.support.tools if x.name == "escalate_complaint")
            tool.run(issue_summary="rude driver", contact=EMAIL)
            return "Your ticket has been saved."

    monkeypatch.setattr(crew, "Crew", ForgetfulCrew)
    monkeypatch.setattr(crew, "validate_output_scope", lambda message, reply: reply)
    reply = crew.run_support_crew("s", f"complaint: rude driver, {EMAIL}")
    assert query("SELECT ticket_id FROM support_tickets")[0][0] in reply


def test_one_message_creates_only_one_ticket(outbox, query):
    db.save_history("s", "USER", f"complaint, {EMAIL}")
    tool = next(x for x in crew.build_tools("s", [])[1] if x.name == "escalate_complaint")
    with ThreadPoolExecutor(4) as pool:
        replies = list(pool.map(lambda i: tool.run(issue_summary=f"torn box {i}", contact=EMAIL), range(4)))
    rows = query("SELECT ticket_id FROM support_tickets")
    assert len(rows) == 1 and len(outbox) == 1
    assert all(rows[0][0] in reply for reply in replies)


@pytest.mark.parametrize("contact,linked", [(EMAIL, True), ("stranger@example.com", False)])
def test_forgotten_order_id_is_filled_in_only_for_its_owner(contact, linked, outbox, place_order, query):
    oid = place_order()
    db.save_history("s", "USER", f"{oid.lower()} arrived damaged, {contact}")
    escalate_tool("s").run(issue_summary="damaged", contact=contact)
    assert query("SELECT order_id FROM support_tickets")[0][0] == (oid if linked else "")
