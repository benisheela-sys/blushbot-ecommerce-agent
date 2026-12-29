"""Offline test setup: temporary database, no email, no OpenAI calls."""
import os
import tempfile

# Must be set before Backend is imported; load_dotenv() does not override these.
os.environ.update(
    BLUSHBOT_DATA_DIR=tempfile.mkdtemp(prefix="blushbot-tests-"),
    OPENAI_API_KEY="offline-test-key",
    SMTP_EMAIL="",
    SMTP_PASSWORD="",
    SUPPORT_EMAIL="support@store.test",
    CREWAI_TRACING_ENABLED="false",
    CREWAI_TELEMETRY_OPT_OUT="true",
)

import pytest

from Backend import db, guardrails, rag, tools

EMAIL, PHONE = "tess@example.com", "9876543210"


@pytest.fixture(autouse=True)
def clean_store(monkeypatch):
    with db.get_conn() as conn:
        for table in ("orders", "carts", "last_orders", "order_access", "chat_history", "support_tickets", "products"):
            conn.execute(f"DELETE FROM {table}")
    db.init_db()
    open(db.HISTORY_FILE_PATH, "w", encoding="utf-8").close()

    def no_network(*args, **kwargs):
        raise AssertionError("offline tests must not call OpenAI")

    monkeypatch.setattr(guardrails, "_get_client", no_network)
    monkeypatch.setattr(rag, "_get_client", no_network)


@pytest.fixture
def outbox(monkeypatch):
    """Capture emails instead of sending them."""
    sent = []
    monkeypatch.setattr(tools, "_send_email", lambda **kw: (sent.append(kw), True)[1])
    return sent


@pytest.fixture
def query():
    return lambda sql, *args: db.get_conn().execute(sql, args).fetchall()


@pytest.fixture
def place_order():
    import re

    def _place(session="owner", product="P0003", qty=1, email=EMAIL, phone=PHONE):
        tools.manage_cart(session, "add", product, qty)
        reply = tools.place_or_merge_order(session, "Tess", email, phone)
        return re.search(r"ORD-\w{6}", reply)[0]

    return _place
