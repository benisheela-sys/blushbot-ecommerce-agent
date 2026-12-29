import os
import re
from concurrent.futures import ThreadPoolExecutor

import pytest
from openpyxl import load_workbook

from Backend import tools as t
from conftest import EMAIL, PHONE


@pytest.fixture
def stock(query):
    return lambda pid: query("SELECT quantity FROM products WHERE product_id = ?", pid)[0][0]


def test_cart_add_remove_and_stock_cap():
    t.manage_cart("s", "add", "P0002", 2)
    assert t.get_cart_data("s")["subtotal"] == 400.0
    assert "(Qty: 47)" in t.set_cart_items_bulk("s", [{"product_id": "P0002", "quantity": 999}])
    t.manage_cart("s", "remove", "P0002")
    assert t.get_cart_data("s")["items"] == []


@pytest.mark.parametrize("name,email,phone", [
    ("", EMAIL, PHONE), ("Tess", "not-an-email", PHONE), ("Tess", EMAIL, "12345"), ("Tess", EMAIL, "5876543210"),
])
def test_checkout_rejects_bad_details(name, email, phone, query):
    t.manage_cart("s", "add", "P0001", 1)
    assert "Checkout failed" in t.place_or_merge_order("s", name, email, phone)
    assert query("SELECT * FROM orders") == []


def test_order_deducts_stock_and_cancel_restores_it(place_order, stock):
    oid = place_order(product="P0001", qty=3)
    assert stock("P0001") == 46
    assert "successfully cancelled" in t.cancel_order(oid, EMAIL)
    assert stock("P0001") == 49
    invoice = load_workbook(os.path.join(t.OUTPUT_DIR, f"{oid}.xlsx")).active
    assert "Cancelled" in invoice["A4"].value


def test_second_checkout_merges_and_updates_contact(place_order, stock, query):
    first = place_order(product="P0003", qty=1)
    assert place_order(product="P0005", qty=1, email="new@example.com") == first
    assert {r[0] for r in query("SELECT customer_email FROM orders WHERE order_id = ?", first)} == {"new@example.com"}


def test_concurrent_checkouts_cannot_oversell(stock):
    for i in range(6):
        t.manage_cart(f"s{i}", "add", "P0001", 30)
    with ThreadPoolExecutor(6) as pool:
        replies = list(pool.map(lambda i: t.place_or_merge_order(f"s{i}", "Tess", EMAIL, PHONE), range(6)))
    assert sum("**confirmed**" in r for r in replies) == 1
    assert stock("P0001") == 19


def test_concurrent_cancellations_restore_stock_once(place_order, stock):
    oid = place_order(product="P0001", qty=5)
    with ThreadPoolExecutor(6) as pool:
        replies = list(pool.map(lambda _: t.cancel_order(oid, EMAIL), range(6)))
    assert sum("successfully cancelled" in r for r in replies) == 1
    assert stock("P0001") == 49
