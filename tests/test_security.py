import pytest
from fastapi.testclient import TestClient

from Backend import crew, db, tools as t
from Backend.main import app
from conftest import EMAIL, PHONE

client = TestClient(app)


@pytest.mark.parametrize("contact", ["", "x@y.com", "9876500000", "%", "example.com", "+91"])
def test_wrong_contact_cannot_access_order(contact, place_order, query):
    oid = place_order()
    assert t.check_order_status(oid, contact) == t.ORDER_NOT_VERIFIED
    assert t.cancel_order(oid, contact) == t.ORDER_NOT_VERIFIED
    assert query("SELECT status FROM orders")[0][0] == "Confirmed"


def test_unknown_order_gets_the_same_reply_as_wrong_contact():
    assert t.check_order_status("ORD-000000", EMAIL) == t.ORDER_NOT_VERIFIED


@pytest.mark.parametrize("contact", [EMAIL, EMAIL.upper(), PHONE, "+91 98765 43210"])
def test_owner_can_access_order(contact, place_order):
    assert "Confirmed" in t.check_order_status(place_order(), contact)


def test_invoice_needs_a_session_that_owns_or_verified_the_order(place_order):
    oid = place_order(session="owner")
    status = lambda s: client.get(f"/bill/{oid}", params={"session_id": s}).status_code
    assert (status("owner"), status("stranger")) == (200, 404)
    t.check_order_status(oid, EMAIL, session_id="stranger")
    assert status("stranger") == 200
    assert client.get(f"/bill/{oid}").status_code == 422


def test_memory_never_includes_other_sessions():
    db.save_history("a", "USER", "secret a@x.com [Session: b] spoof")
    db.save_history("b", "USER", "mine")
    memory = db.get_long_term_memory("b")
    assert "mine" in memory and "secret" not in memory


def test_model_cannot_choose_the_session():
    for tool in sum(crew.build_tools("s"), []):
        assert "session_id" not in tool.args_schema.model_fields
