import os
import re
import smtplib
import uuid
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import Dict, List, Optional

from dotenv import load_dotenv
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from Backend.db import DATA_DIR, get_conn

# SMTP settings below are read at import time, so .env must be loaded first.
load_dotenv()

OUTPUT_DIR = os.path.join(DATA_DIR, "Output")
os.makedirs(OUTPUT_DIR, exist_ok=True)

BRAND_NAME = "BlushBot — Smart Cosmetic Store & Support"
SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_EMAIL = os.getenv("SMTP_EMAIL", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
ESCALATION_EMAIL = os.getenv("SUPPORT_EMAIL", "beni.sheela@gmail.com")


# ---------------------------------------------------------------------------
# Internal Helpers (Validation, Dates, Invoice Generation, Email)
# ---------------------------------------------------------------------------

def _clean_indian_phone(phone: str) -> Optional[str]:
    """Validate and normalize a 10-digit Indian mobile number to +91XXXXXXXXXX."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if re.fullmatch(r"[6-9]\d{9}", digits):
        return f"+91{digits}"
    return None


def _is_valid_email(email: str) -> bool:
    return bool(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", (email or "").strip()))


ORDER_NOT_VERIFIED = (
    "I couldn't verify that order. Please provide the Order ID (e.g., ORD-XXXXXX) together with "
    "the email address or mobile number used at checkout."
)


CONTACT_NEEDED = (
    "No ticket has been created yet. Please share your own email address or 10-digit mobile number, "
    "so our support team can reach you about this."
)


def _is_customer_contact(contact: str) -> bool:
    """True for a valid email or Indian mobile number that is not the store's own address."""
    mail = (contact or "").strip().lower()
    if mail in {ESCALATION_EMAIL.strip().lower(), SMTP_EMAIL.strip().lower()}:
        return False
    return _is_valid_email(mail) or _clean_indian_phone(mail) is not None


def contact_in_text(contact: str, text: str) -> bool:
    """True if the email or phone number was actually written in text."""
    mail = (contact or "").strip().lower()
    if _is_valid_email(mail):
        return re.search(rf"(?<![\w.+-]){re.escape(mail)}(?![\w-]|\.\w)", text.lower()) is not None
    phone = _clean_indian_phone(contact)
    return phone is not None and phone[3:] in re.sub(r"[\s().-]", "", text)


def find_contact(text: str) -> str:
    """Return the last customer email or mobile number written in text, or an empty string."""
    found = re.findall(
        r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|(?<![\w])(?:\+?91[\s-]?|0)?[6-9](?:[\s-]?\d){9}(?!\d)", text
    )
    return next((c for c in reversed(found) if _is_customer_contact(c)), "")


def _contact_matches(order_rows, contact: str) -> bool:
    """True if contact is the email or phone number stored on the order."""
    mail = (contact or "").strip().lower()
    phone = _clean_indian_phone(contact)
    return any(
        (mail and mail == r["customer_email"].strip().lower())
        or (phone and phone == _clean_indian_phone(r["phone_number"]))
        for r in order_rows
    )


def find_owned_order(text: str, contact: str) -> str:
    """Return the last Order ID written in text that contact matches, or an empty string."""
    for oid in reversed(re.findall(r"\bORD-[A-Z0-9]{6}\b", text.upper())):
        with get_conn() as conn:
            rows = conn.execute(
                "SELECT customer_email, phone_number FROM orders WHERE UPPER(order_id) = ?", (oid,)
            ).fetchall()
        if _contact_matches(rows, contact):
            return oid
    return ""


def _grant_order_access(conn, session_id: str, order_id: str) -> None:
    if session_id:
        conn.execute(
            "INSERT OR IGNORE INTO order_access (session_id, order_id) VALUES (?, ?)",
            (session_id, order_id),
        )


def has_order_access(session_id: str, order_id: str) -> bool:
    """True if this session placed the order or has verified ownership of it."""
    with get_conn() as conn:
        return conn.execute(
            "SELECT 1 FROM order_access WHERE session_id = ? AND order_id = ?",
            (session_id, order_id),
        ).fetchone() is not None


def _add_business_days(start_dt: datetime, business_days: int) -> datetime:
    current = start_dt
    added = 0
    while added < business_days:
        current += timedelta(days=1)
        if current.weekday() < 5:
            added += 1
    return current


def _format_eta_window(order_date_str: str) -> str:
    try:
        base_dt = datetime.strptime(order_date_str, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        try:
            base_dt = datetime.fromisoformat(order_date_str)
        except ValueError:
            base_dt = datetime.now()
    start_eta = _add_business_days(base_dt, 2).strftime("%B %d, %Y (%A)")
    end_eta = _add_business_days(base_dt, 3).strftime("%B %d, %Y (%A)")
    return f"Between {start_eta} and {end_eta} (2 to 3 business working days)."


def _generate_invoice_xlsx(
    order_id: str,
    customer_name: str,
    email: str,
    phone: str,
    items: List[Dict],
    total_amount: float,
    order_date: str,
    status: str = "Confirmed",
) -> str:
    """Create or overwrite a formatted .xlsx invoice in Backend/Data/Output."""
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    filepath = os.path.join(OUTPUT_DIR, f"{order_id}.xlsx")

    wb = Workbook()
    ws = wb.active
    ws.title = "Invoice"

    header_fill = PatternFill(start_color="D81B60", end_color="D81B60", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    bold_font = Font(bold=True)

    ws["A1"] = BRAND_NAME
    ws["A1"].font = Font(size=14, bold=True, color="D81B60")
    ws["A2"] = f"Order ID: {order_id}"
    ws["A3"] = f"Order Date: {order_date}"
    ws["A4"] = f"Status: {status}"
    ws["A5"] = f"Customer: {customer_name} | Email: {email} | Phone: {phone}"

    headers = ["Product ID", "Product Name", "Quantity", "Unit Price (INR)", "Subtotal (INR)"]
    start_row = 7
    for col_idx, text in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=col_idx, value=text)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    row_idx = start_row + 1
    for item in items:
        qty = int(item["quantity"])
        price = float(item["unit_price"])
        subtotal = round(qty * price, 2)
        ws.cell(row=row_idx, column=1, value=str(item["product_id"]))
        ws.cell(row=row_idx, column=2, value=item["product_name"])
        ws.cell(row=row_idx, column=3, value=qty)
        ws.cell(row=row_idx, column=4, value=price)
        ws.cell(row=row_idx, column=5, value=subtotal)
        row_idx += 1

    ws.cell(row=row_idx + 1, column=4, value="Grand Total (INR)").font = bold_font
    ws.cell(row=row_idx + 1, column=5, value=round(total_amount, 2)).font = bold_font

    for col_letter, width in [("A", 14), ("B", 42), ("C", 12), ("D", 18), ("E", 18)]:
        ws.column_dimensions[col_letter].width = width

    wb.save(filepath)
    return filepath


def _send_email(
    to_email: str,
    subject: str,
    body: str,
    attachment_path: Optional[str] = None,
) -> bool:
    """Send an SMTP email with an optional .xlsx attachment."""
    if not SMTP_EMAIL or not SMTP_PASSWORD or not to_email:
        return False

    msg = EmailMessage()
    msg["From"] = f"BlushBot Support <{SMTP_EMAIL}>"
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body)

    if attachment_path and os.path.exists(attachment_path):
        with open(attachment_path, "rb") as f:
            msg.add_attachment(
                f.read(),
                maintype="application",
                subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                filename=os.path.basename(attachment_path),
            )

    with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=20) as server:
        server.starttls()
        server.login(SMTP_EMAIL, SMTP_PASSWORD)
        server.send_message(msg)
    return True


def _format_cart_markdown(conn, session_id: str, highlight_category: str = "") -> str:
    rows = conn.execute(
        """
        SELECT product_id, product_name, unit_price, quantity, total_amount
        FROM carts
        WHERE session_id = ?
        ORDER BY product_id ASC
        """,
        (session_id,),
    ).fetchall()

    if not rows:
        return "Your cart is currently empty."

    subtotal = sum(float(r["total_amount"]) for r in rows)
    lines = [
        "**Current Cart:**\n",
        "| Product Name | Unit Price | Qty | Total |",
        "| :--- | :---: | :---: | :---: |",
    ]
    for r in rows:
        lines.append(
            f"| {r['product_name']} | ₹{float(r['unit_price']):.2f} | {int(r['quantity'])} | ₹{float(r['total_amount']):.2f} |"
        )
    lines.append(f"\n**Cart Subtotal:** ₹{subtotal:.2f}")

    # Same-category cross-sell suggestion
    cart_pids = [r["product_id"] for r in rows]
    if not highlight_category and cart_pids:
        cat_row = conn.execute(
            "SELECT category FROM products WHERE product_id = ?", (cart_pids[-1],)
        ).fetchone()
        if cat_row:
            highlight_category = cat_row["category"]

    if highlight_category:
        placeholders = ",".join("?" for _ in cart_pids)
        rec = conn.execute(
            f"""
            SELECT product_name, price FROM products
            WHERE category = ? AND quantity > 0 AND product_id NOT IN ({placeholders})
            ORDER BY product_id ASC LIMIT 1
            """,
            [highlight_category, *cart_pids],
        ).fetchone()
        if rec:
            lines.append(
                f"\n💡 **You might also like ({highlight_category}):** **{rec['product_name']}** — ₹{float(rec['price']):.2f}"
            )

    lines.append("\nWould you like to add any other products, or are you ready to generate the bill?")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# FastAPI / Streamlit Cart Endpoints Helpers
# ---------------------------------------------------------------------------

def get_cart_data(session_id: str) -> Dict:
    """Return structured cart items and subtotal for Streamlit sidebar."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT product_id, product_name, unit_price, quantity, total_amount
            FROM carts
            WHERE session_id = ?
            ORDER BY product_id ASC
            """,
            (session_id,),
        ).fetchall()

    items = [
        {
            "ProductID": r["product_id"],
            "ProductName": r["product_name"],
            "UnitPrice": float(r["unit_price"]),
            "Quantity": int(r["quantity"]),
            "TotalAmount": float(r["total_amount"]),
        }
        for r in rows
    ]
    subtotal = round(sum(i["TotalAmount"] for i in items), 2)
    return {"session_id": session_id, "items": items, "subtotal": subtotal}


def clear_session_cart(session_id: str) -> str:
    with get_conn() as conn:
        conn.execute("DELETE FROM carts WHERE session_id = ?", (session_id,))
    return "Your cart has been cleared."


def set_cart_items_bulk(session_id: str, items: List[Dict]) -> str:
    """Add multiple selected catalog products to session cart from Streamlit UI."""
    added_labels: List[str] = []
    last_category = ""

    with get_conn() as conn:
        for item in items:
            qty = int(item.get("quantity", 0))
            if qty <= 0:
                continue
            pid = (item.get("product_id") or "").strip().upper()
            pname = (item.get("product_name") or "").strip()

            product = conn.execute(
                """
                SELECT product_id, category, product_name, price, quantity
                FROM products
                WHERE UPPER(product_id) = ? OR LOWER(product_name) = ?
                LIMIT 1
                """,
                (pid, pname.lower()),
            ).fetchone()

            if not product or int(product["quantity"]) <= 0:
                continue

            existing = conn.execute(
                "SELECT quantity FROM carts WHERE session_id = ? AND product_id = ?",
                (session_id, product["product_id"]),
            ).fetchone()

            current_qty = int(existing["quantity"]) if existing else 0
            new_qty = min(current_qty + qty, int(product["quantity"]))
            unit_price = float(product["price"])
            total_amt = round(unit_price * new_qty, 2)

            if existing:
                conn.execute(
                    """
                    UPDATE carts
                    SET quantity = ?, unit_price = ?, total_amount = ?
                    WHERE session_id = ? AND product_id = ?
                    """,
                    (new_qty, unit_price, total_amt, session_id, product["product_id"]),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO carts (session_id, product_id, product_name, unit_price, quantity, total_amount)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (session_id, product["product_id"], product["product_name"], unit_price, new_qty, total_amt),
                )

            last_category = product["category"]
            added_labels.append(f"{product['product_name']} (Qty: {new_qty})")

        if not added_labels:
            return "No items with quantity greater than 0 were selected. Please enter a quantity and try again."

        cart_md = _format_cart_markdown(conn, session_id, highlight_category=last_category)
        return f"**Added to cart:** {', '.join(added_labels)}\n\n{cart_md}"


# ---------------------------------------------------------------------------
# Order Agent Tools (store.db: Products, Cart Queries, Order Queries)
# ---------------------------------------------------------------------------

def search_products(query: str = "", category: str = "") -> str:
    """Search live store.db cosmetic inventory by category or product name."""
    with get_conn() as conn:
        sql = "SELECT product_id, category, product_name, price, quantity FROM products WHERE 1=1"
        params: List = []

        if category.strip():
            sql += " AND LOWER(category) LIKE ?"
            params.append(f"%{category.strip().lower()}%")

        if query.strip():
            sql += " AND (LOWER(product_name) LIKE ? OR LOWER(category) LIKE ? OR UPPER(product_id) = ?)"
            q = f"%{query.strip().lower()}%"
            params.extend([q, q, query.strip().upper()])

        sql += " ORDER BY product_id ASC"
        rows = conn.execute(sql, params).fetchall()

        if not rows:
            cats = [
                r["category"]
                for r in conn.execute("SELECT DISTINCT category FROM products ORDER BY category").fetchall()
            ]
            return (
                f"No matching products found for query='{query}' category='{category}'.\n"
                f"Available categories you can browse:\n" + "\n".join(f"- {c}" for c in cats)
            )

        header_label = f" in the **{category.strip()}** category" if category.strip() else ""
        lines = [
            f"Here are the available products{header_label}:\n",
            "| Product ID | Product Name | Category | Unit Price | Available Quantity |",
            "| :--- | :--- | :--- | :---: | :---: |",
        ]
        for r in rows:
            lines.append(
                f"| {r['product_id']} | {r['product_name']} | {r['category']} | ₹{float(r['price']):.2f} | {int(r['quantity'])} |"
            )
        lines.append("\nPlease enter the quantities you'd like for each product and click **Add Selected to Cart**, or tell me which items to add!")
        return "\n".join(lines)


def manage_cart(
    session_id: str,
    action: str,
    product_id: str = "",
    quantity: int = 1,
) -> str:
    """Handle Cart Queries (view, add, remove, clear) directly against store.db."""
    act = (action or "view").strip().lower()
    if act not in {"view", "add", "remove", "clear"}:
        return "Invalid cart action. Use one of: view, add, remove, clear."

    with get_conn() as conn:
        if act == "clear":
            conn.execute("DELETE FROM carts WHERE session_id = ?", (session_id,))
            return "Your cart has been cleared."

        if act in {"add", "remove"}:
            if not product_id.strip():
                return "Please specify a valid Product ID or Product Name."

            product = conn.execute(
                """
                SELECT product_id, category, product_name, price, quantity
                FROM products
                WHERE UPPER(product_id) = ? OR LOWER(product_name) LIKE ?
                LIMIT 1
                """,
                (product_id.strip().upper(), f"%{product_id.strip().lower()}%"),
            ).fetchone()

            if not product:
                return f"Product '{product_id}' was not found in our catalog."

            pid = product["product_id"]
            if act == "remove":
                conn.execute(
                    "DELETE FROM carts WHERE session_id = ? AND product_id = ?",
                    (session_id, pid),
                )
                cart_md = _format_cart_markdown(conn, session_id)
                return f"Removed **{product['product_name']}** from your cart.\n\n{cart_md}"

            if quantity <= 0:
                return "Quantity must be at least 1."
            if int(product["quantity"]) <= 0:
                return f"Sorry, **{product['product_name']}** is currently out of stock."

            existing = conn.execute(
                "SELECT quantity FROM carts WHERE session_id = ? AND product_id = ?",
                (session_id, pid),
            ).fetchone()
            new_qty = (int(existing["quantity"]) if existing else 0) + int(quantity)

            capped_note = ""
            if new_qty > int(product["quantity"]):
                new_qty = int(product["quantity"])
                capped_note = f" (capped to maximum available stock: {product['quantity']})"

            unit_price = float(product["price"])
            total_amt = round(unit_price * new_qty, 2)

            if existing:
                conn.execute(
                    """
                    UPDATE carts
                    SET quantity = ?, unit_price = ?, total_amount = ?
                    WHERE session_id = ? AND product_id = ?
                    """,
                    (new_qty, unit_price, total_amt, session_id, pid),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO carts (session_id, product_id, product_name, unit_price, quantity, total_amount)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (session_id, pid, product["product_name"], unit_price, new_qty, total_amt),
                )

            cart_md = _format_cart_markdown(conn, session_id, highlight_category=product["category"])
            return f"**Added to cart:** {product['product_name']} (Qty: {new_qty}){capped_note}\n\n{cart_md}"

        return _format_cart_markdown(conn, session_id)


def place_or_merge_order(
    session_id: str,
    customer_name: str,
    email: str,
    phone: str,
) -> str:
    """Validate customer details, deduct stock in store.db, create/merge Confirmed order, generate .xlsx bill, and send confirmation email."""
    if not customer_name or not customer_name.strip():
        return "Checkout failed: Customer Name is required."
    if not _is_valid_email(email):
        return "Checkout failed: Please provide a valid Email ID."
    clean_phone = _clean_indian_phone(phone)
    if not clean_phone:
        return "Checkout failed: Please provide a valid 10-digit Indian Mobile Number (starting with 6-9)."

    with get_conn() as conn:
        # Take the write lock before reading stock so concurrent checkouts cannot oversell.
        conn.execute("BEGIN IMMEDIATE")
        cart_rows = conn.execute(
            """
            SELECT c.product_id, c.product_name, c.unit_price, c.quantity, c.total_amount, p.quantity AS stock
            FROM carts c
            JOIN products p ON p.product_id = c.product_id
            WHERE c.session_id = ?
            """,
            (session_id,),
        ).fetchall()

        if not cart_rows:
            return "Your cart is currently empty. Please add products to your cart before generating a bill."

        for r in cart_rows:
            if int(r["quantity"]) > int(r["stock"]):
                return (
                    f"Insufficient stock for **{r['product_name']}**: requested {r['quantity']}, "
                    f"only {r['stock']} available."
                )

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        last_order_row = conn.execute(
            "SELECT order_id FROM last_orders WHERE session_id = ?", (session_id,)
        ).fetchone()

        active_order_id = None
        order_date = now_str
        if last_order_row:
            existing_order = conn.execute(
                "SELECT order_id, order_date, status FROM orders WHERE order_id = ? LIMIT 1",
                (last_order_row["order_id"],),
            ).fetchone()
            if existing_order and existing_order["status"] == "Confirmed":
                active_order_id = existing_order["order_id"]
                order_date = existing_order["order_date"]

        if active_order_id:
            order_id = active_order_id
            action_label = "updated and merged into your existing Confirmed order"
        else:
            order_id = f"ORD-{uuid.uuid4().hex[:6].upper()}"
            action_label = "confirmed"

        for r in cart_rows:
            pid = r["product_id"]
            qty = int(r["quantity"])
            unit_price = float(r["unit_price"])

            existing_line = conn.execute(
                "SELECT id, quantity FROM orders WHERE order_id = ? AND product_id = ?",
                (order_id, pid),
            ).fetchone()

            if existing_line:
                merged_qty = int(existing_line["quantity"]) + qty
                merged_total = round(merged_qty * unit_price, 2)
                conn.execute(
                    """
                    UPDATE orders
                    SET customer_name = ?, customer_email = ?, phone_number = ?,
                        unit_price = ?, quantity = ?, total_amount = ?
                    WHERE id = ?
                    """,
                    (customer_name.strip(), email.strip(), clean_phone, unit_price, merged_qty, merged_total, existing_line["id"]),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO orders (
                        order_id, order_date, customer_name, customer_email, phone_number,
                        product_id, product_name, unit_price, quantity, total_amount, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Confirmed')
                    """,
                    (
                        order_id,
                        order_date,
                        customer_name.strip(),
                        email.strip(),
                        clean_phone,
                        pid,
                        r["product_name"],
                        unit_price,
                        qty,
                        round(unit_price * qty, 2),
                    ),
                )

            conn.execute(
                "UPDATE products SET quantity = quantity - ? WHERE product_id = ?",
                (qty, pid),
            )

        conn.execute(
            """
            INSERT INTO last_orders (session_id, order_id)
            VALUES (?, ?)
            ON CONFLICT(session_id) DO UPDATE SET order_id = excluded.order_id
            """,
            (session_id, order_id),
        )
        # A merge can change contact details; keep them identical on every line of the order.
        conn.execute(
            "UPDATE orders SET customer_name = ?, customer_email = ?, phone_number = ? WHERE order_id = ?",
            (customer_name.strip(), email.strip(), clean_phone, order_id),
        )
        _grant_order_access(conn, session_id, order_id)
        conn.execute("DELETE FROM carts WHERE session_id = ?", (session_id,))

        all_order_rows = conn.execute(
            "SELECT product_id, product_name, unit_price, quantity, total_amount FROM orders WHERE order_id = ?",
            (order_id,),
        ).fetchall()

    final_items = [dict(r) for r in all_order_rows]
    grand_total = round(sum(float(i["total_amount"]) for i in final_items), 2)

    invoice_path = _generate_invoice_xlsx(
        order_id=order_id,
        customer_name=customer_name.strip(),
        email=email.strip(),
        phone=clean_phone,
        items=final_items,
        total_amount=grand_total,
        order_date=order_date,
        status="Confirmed",
    )

    eta_text = _format_eta_window(order_date)
    item_summary = "\n".join(
        f"  - {i['quantity']} × {i['product_name']} (₹{float(i['total_amount']):.2f})"
        for i in final_items
    )

    email_sent = False
    try:
        email_sent = _send_email(
            to_email=email.strip(),
            subject=f"BlushBot Order Confirmation — {order_id}",
            body=(
                f"Hi {customer_name.strip()},\n\n"
                f"Your order {order_id} has been {action_label}!\n\n"
                f"Items Ordered:\n{item_summary}\n\n"
                f"Grand Total: ₹{grand_total:.2f}\n"
                f"Expected Delivery: {eta_text}\n\n"
                f"Your billing sheet ({order_id}.xlsx) is attached.\n\n"
                f"Warm regards,\n{BRAND_NAME}"
            ),
            attachment_path=invoice_path,
        )
    except Exception:
        email_sent = False

    mail_note = (
        f"A billing sheet has been saved, and a confirmation email has been sent to **{email.strip()}**."
        if email_sent
        else f"The billing sheet **{order_id}.xlsx** has been saved for your records."
    )

    return (
        f"Your order has been **{action_label}**! Here are the details:\n\n"
        f"- **Order ID:** {order_id}\n"
        f"- **Date:** {order_date}\n"
        f"- **Customer:** {customer_name.strip()} ({email.strip()}, {clean_phone})\n"
        f"- **Items Ordered:**\n{item_summary}\n"
        f"- **Grand Total:** ₹{grand_total:.2f}\n"
        f"- **Expected Delivery:** {eta_text}\n\n"
        f"{mail_note}"
    )


def cancel_order(order_id: str, contact: str, session_id: str = "") -> str:
    """Verify contact (email or phone on the order), cancel a Confirmed order in store.db, restore stock, update .xlsx invoice, and return live DB status."""
    oid = (order_id or "").strip().upper()
    if not oid or not (contact or "").strip():
        return ORDER_NOT_VERIFIED

    with get_conn() as conn:
        # Lock first so two simultaneous cancellations cannot both restore stock.
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            """
            SELECT product_id, product_name, quantity, status, customer_email, phone_number
            FROM orders
            WHERE UPPER(order_id) = ?
            """,
            (oid,),
        ).fetchall()

        # Same reply for unknown and mismatched orders, so valid Order IDs cannot be discovered.
        if not rows or not _contact_matches(rows, contact):
            return ORDER_NOT_VERIFIED
        _grant_order_access(conn, session_id, oid)

        current_status = rows[0]["status"]
        if current_status == "Cancelled":
            return f"Order **{oid}** is already **Cancelled** (Status: {current_status})."
        if current_status != "Confirmed":
            return (
                f"Order **{oid}** currently has status **{current_status}** and cannot be cancelled automatically. "
                "Would you like me to escalate this request to our support team?"
            )

        for r in rows:
            conn.execute(
                "UPDATE products SET quantity = quantity + ? WHERE product_id = ?",
                (int(r["quantity"]), r["product_id"]),
            )
        conn.execute(
            "UPDATE orders SET status = 'Cancelled' WHERE UPPER(order_id) = ?",
            (oid,),
        )

        # Re-read the updated row directly from store.db so status comes from the status column
        updated_rows = conn.execute(
            """
            SELECT order_id, order_date, customer_name, customer_email, phone_number,
                   product_id, product_name, unit_price, quantity, total_amount, status
            FROM orders
            WHERE UPPER(order_id) = ?
            ORDER BY id ASC
            """,
            (oid,),
        ).fetchall()

    first = updated_rows[0]
    db_status = first["status"]  # Picked directly from orders.status column ('Cancelled')
    final_items = [dict(r) for r in updated_rows]
    grand_total = round(sum(float(i["total_amount"]) for i in final_items), 2)

    # Regenerate the .xlsx invoice so Row 4 reflects Status: Cancelled
    _generate_invoice_xlsx(
        order_id=first["order_id"],
        customer_name=first["customer_name"],
        email=first["customer_email"],
        phone=first["phone_number"],
        items=final_items,
        total_amount=grand_total,
        order_date=first["order_date"],
        status=db_status,
    )

    items_summary = "\n".join(
        f"  - {i['product_name']} (x{int(i['quantity'])})" for i in final_items
    )

    return (
        f"Your order **{first['order_id']}** has been successfully cancelled. Here are the updated details from our database:\n\n"
        f"- **Order ID:** {first['order_id']}\n"
        f"- **Status:** {db_status}\n"
        f"- **Customer:** {first['customer_name']} ({first['customer_email']})\n"
        f"- **Items:**\n{items_summary}\n"
        f"- **Grand Total:** ₹{grand_total:.2f}\n"
        f"- **Order Date:** {first['order_date']}\n\n"
        "All item quantities have been restored to live inventory, and your invoice status has been updated to **Cancelled**."
    )


def check_order_status(order_id: str, contact: str, session_id: str = "") -> str:
    """Look up an order in store.db after verifying contact (email or phone on the order)."""
    oid = (order_id or "").strip().upper()
    if not oid or not (contact or "").strip():
        return ORDER_NOT_VERIFIED

    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT order_id, order_date, customer_name, customer_email, phone_number,
                   product_id, product_name, unit_price, quantity, total_amount, status
            FROM orders
            WHERE UPPER(order_id) = ?
            ORDER BY id ASC
            """,
            (oid,),
        ).fetchall()
        if not rows or not _contact_matches(rows, contact):
            return ORDER_NOT_VERIFIED
        _grant_order_access(conn, session_id, oid)

    grouped: Dict[str, List] = {}
    for r in rows:
        grouped.setdefault(r["order_id"], []).append(r)

    blocks = []
    for k_oid, order_rows in list(grouped.items())[:5]:
        first = order_rows[0]
        db_status = first["status"]  # Picked directly from orders.status column
        total = sum(float(x["total_amount"]) for x in order_rows)
        items_str = "\n".join(
            f"  - {x['product_name']} (x{int(x['quantity'])})" for x in order_rows
        )

        block = (
            f"- **Order ID:** {k_oid}\n"
            f"- **Status:** {db_status}\n"
            f"- **Customer Name:** {first['customer_name']}\n"
            f"- **Customer Email:** {first['customer_email']}\n"
            f"- **Items Ordered:**\n{items_str}\n"
            f"- **Grand Total:** ₹{total:.2f}\n"
            f"- **Order Date:** {first['order_date']}"
        )
        if db_status == "Confirmed":
            block += f"\n- **Expected Delivery Date:** {_format_eta_window(first['order_date'])}"

        blocks.append(block)

    return "\n\n---\n\n".join(blocks)



# ---------------------------------------------------------------------------
# Support Agent Escalation Tool (Sends email to beni.sheela@gmail.com)
# ---------------------------------------------------------------------------

def escalate_complaint(
    issue_summary: str,
    order_id: str = "",
    customer_email: str = "",
    customer_name: str = "",
) -> str:
    """Escalate customer complaint/support query with positive feedback and send email to beni.sheela@gmail.com."""
    if not _is_customer_contact(customer_email):
        return CONTACT_NEEDED

    oid = (order_id or "").strip().upper()
    target_support = ESCALATION_EMAIL or "beni.sheela@gmail.com"
    order_details_block = "No specific Order ID provided."

    if oid:
        with get_conn() as conn:
            order_rows = conn.execute(
                "SELECT * FROM orders WHERE UPPER(order_id) = ? ORDER BY id ASC", (oid,)
            ).fetchall()

        if not order_rows or not _contact_matches(order_rows, customer_email):
            return (
                f"{ORDER_NOT_VERIFIED} If you'd rather escalate without an Order ID, just let me know "
                "and I will gladly forward your request to our support team right away!"
            )

        first = order_rows[0]
        total = sum(float(x["total_amount"]) for x in order_rows)
        items_list = ", ".join(f"{x['product_name']} (x{int(x['quantity'])})" for x in order_rows)
        customer_name = customer_name or first["customer_name"]
        customer_email = first["customer_email"]
        order_details_block = (
            f"Order ID: {first['order_id']}\n"
            f"Order Date: {first['order_date']}\n"
            f"Order Status: {first['status']}\n"
            f"Customer Name: {customer_name}\n"
            f"Customer Email: {customer_email}\n"
            f"Phone Number: {first['phone_number']}\n"
            f"Items: {items_list}\n"
            f"Grand Total: ₹{total:.2f}"
        )

    ticket_id = f"ESC-{uuid.uuid4().hex[:6].upper()}"
    created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    # Save before emailing, so the request survives a failed email.
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO support_tickets
                (ticket_id, created_at, order_id, customer_name, customer_contact, issue_summary)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (ticket_id, created_at, oid, customer_name or "", customer_email or "", issue_summary.strip()),
        )
    email_subject = f"[BlushBot Escalation {ticket_id}] {f'Order {oid}' if oid else 'Customer Support Request'}"
    email_body = (
        f"Hello Support Team,\n\n"
        f"A customer support escalation has been raised via BlushBot.\n\n"
        f"Escalation Ticket ID: {ticket_id}\n"
        f"Timestamp: {created_at}\n"
        f"Customer Name: {customer_name or 'Not provided'}\n"
        f"Customer Email: {customer_email or 'Not provided'}\n\n"
        f"--- Order Details ---\n"
        f"{order_details_block}\n\n"
        f"--- Customer Issue Summary ---\n"
        f"{issue_summary.strip()}\n\n"
        f"Please follow up with the customer at your earliest convenience.\n"
        f"— {BRAND_NAME}"
    )

    email_sent = False
    try:
        email_sent = _send_email(
            to_email=target_support,
            subject=email_subject,
            body=email_body,
        )
    except Exception as exc:
        print(f"Support ticket {ticket_id}: email failed ({type(exc).__name__}: {exc})", flush=True)

    if email_sent:
        with get_conn() as conn:
            conn.execute("UPDATE support_tickets SET email_sent = 1 WHERE ticket_id = ?", (ticket_id,))

    delivery_status_msg = (
        f"An escalation email has been sent directly to our support specialist at **{target_support}**."
        if email_sent
        else "Your ticket has been saved for our support team."
    )

    return (
        f"Thank you for bringing this to our attention! We truly value your experience with BlushBot, "
        f"and your request has been prioritized under **Ticket ID: {ticket_id}**.\n\n"
        f"{delivery_status_msg} Our customer care team is reviewing your details and will reach out to you "
        f"{f'at **{customer_email}** ' if customer_email else ''}shortly to resolve this smoothly!"
    )
