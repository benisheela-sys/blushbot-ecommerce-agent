import os
import re
import uuid
import requests
import streamlit as st
from dotenv import load_dotenv

load_dotenv()

BACKEND_URL = (os.getenv("BACKEND_URL") or "http://127.0.0.1:8000").strip().rstrip("/")

st.set_page_config(
    page_title="BlushBot — Smart Cosmetic Store & Support",
    page_icon="🌸",
    layout="wide",
)

st.title("🌸 BlushBot")
st.caption("Smart Cosmetic Store & Support — Discover products, place orders, track deliveries & get instant help")

if "session_id" not in st.session_state:
    st.session_state.session_id = str(uuid.uuid4())[:8]

if "messages" not in st.session_state:
    try:
        hist_res = requests.get(f"{BACKEND_URL}/history/{st.session_state.session_id}", timeout=15)
        st.session_state.messages = hist_res.json().get("messages", []) if hist_res.ok else []
    except Exception:
        st.session_state.messages = []


def fetch_bill_bytes(order_id: str) -> bytes | None:
    """Fetch the current invoice. Not cached: cancelling or merging an order rewrites it."""
    try:
        res = requests.get(
            f"{BACKEND_URL}/bill/{order_id}",
            params={"session_id": st.session_state.session_id},
            timeout=10,
        )
        return res.content if res.ok else None
    except Exception:
        return None


# --- Sidebar: Live Cart & Session Reset ---
with st.sidebar:
    st.header("🛒 Your Cart")
    cart_items = []
    subtotal = 0.0
    try:
        cart_res = requests.get(f"{BACKEND_URL}/cart/{st.session_state.session_id}", timeout=10)
        if cart_res.ok:
            cart_data = cart_res.json()
            cart_items = cart_data.get("items", [])
            subtotal = cart_data.get("subtotal", 0.0)
    except Exception:
        pass

    if cart_items:
        for item in cart_items:
            st.write(f"**{item['ProductName']}**")
            st.caption(f"Qty: {item['Quantity']} × ₹{item['UnitPrice']:.2f} = **₹{item['TotalAmount']:.2f}**")
        st.divider()
        st.markdown(f"### Subtotal: ₹{subtotal:.2f}")
        if st.button("🗑️ Clear Cart", width="stretch"):
            try:
                res = requests.delete(f"{BACKEND_URL}/cart/{st.session_state.session_id}", timeout=15)
                if res.ok:
                    reply = res.json().get("reply", "Cart cleared.")
                else:
                    reply = f"Error clearing cart (HTTP {res.status_code})."
            except Exception as e:
                reply = f"Error clearing cart: {e}"
            st.session_state.messages.append({"role": "assistant", "content": reply})
            st.rerun()
    else:
        st.info("Your cart is currently empty.")

    st.divider()
    st.caption(f"Session ID: `{st.session_state.session_id}`")
    if st.button("🔄 Start New Chat", width="stretch"):
        st.session_state.session_id = str(uuid.uuid4())[:8]
        st.session_state.messages = []
        st.rerun()


def add_selected_to_cart(selected_items: list[dict]):
    try:
        res = requests.post(
            f"{BACKEND_URL}/cart/add_bulk",
            json={
                "session_id": st.session_state.session_id,
                "items": selected_items,
            },
            timeout=30,
        )
        if res.ok:
            reply = res.json().get("reply", "Cart updated.")
        else:
            reply = f"Error updating cart (HTTP {res.status_code})."
    except Exception as e:
        reply = f"Error updating cart: {e}"

    st.session_state.messages.append({"role": "assistant", "content": reply})
    st.rerun()


def render_bill_download(content: str, msg_idx: int):
    """Renders an Excel invoice download button on order confirmation, cancellation, or explicit bill requests."""
    low = content.lower()
    prev_user_msg = ""
    if msg_idx > 0 and st.session_state.messages[msg_idx - 1]["role"] == "user":
        prev_user_msg = st.session_state.messages[msg_idx - 1]["content"].lower()

    user_requested_bill = any(k in prev_user_msg for k in ("bill", "invoice", "receipt", "download"))
    is_order_action = any(
        k in low for k in ("billing sheet", "has been **confirmed**", "updated and merged", "successfully cancelled")
    )

    if user_requested_bill or is_order_action:
        match = re.search(r"\b(ORD-[A-Z0-9]{6})\b", content)
        if match:
            order_id = match.group(1)
            bill_bytes = fetch_bill_bytes(order_id)
            if bill_bytes:
                st.download_button(
                    label=f"📥 Download Invoice ({order_id}.xlsx)",
                    data=bill_bytes,
                    file_name=f"{order_id}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key=f"dl_{order_id}_{msg_idx}",
                )

def render_message(content: str, msg_idx: int):
    lines = content.splitlines()
    table_start = None
    table_end = None

    for i, line in enumerate(lines):
        low = line.lower()
        if "|" in line and "product name" in low and ("available" in low or "stock" in low) and "total" not in low:
            table_start = i
            j = i + 1
            while j < len(lines) and "|" in lines[j]:
                j += 1
            table_end = j
            break

    if table_start is None:
        st.markdown(content)
        render_bill_download(content, msg_idx)
        return

    before_text = "\n".join(lines[:table_start]).strip()
    if before_text:
        st.markdown(before_text)

    headers = [h.strip().lower() for h in lines[table_start].strip().strip("|").split("|")]
    pid_idx = next((idx for idx, h in enumerate(headers) if "id" in h), None)
    name_idx = next((idx for idx, h in enumerate(headers) if "name" in h), None)
    price_idx = next((idx for idx, h in enumerate(headers) if "price" in h), None)
    qty_idx = next(
        (idx for idx, h in enumerate(headers) if "available" in h or "stock" in h or "qty" in h or "quantity" in h),
        None,
    )

    rows = []
    for row_line in lines[table_start + 2 : table_end]:
        cells = [c.strip() for c in row_line.strip().strip("|").split("|")]
        if name_idx is not None and price_idx is not None and len(cells) > max(name_idx, price_idx):
            pid = cells[pid_idx] if (pid_idx is not None and len(cells) > pid_idx) else ""
            pname = cells[name_idx]
            price = cells[price_idx]
            if price and not price.startswith("₹") and not price.startswith("$"):
                price = f"₹{price}"

            avail_qty = None
            if qty_idx is not None and len(cells) > qty_idx:
                qty_match = re.search(r"\d+", cells[qty_idx])
                if qty_match:
                    avail_qty = int(qty_match.group())

            rows.append((pid, pname, price, avail_qty))

    if rows:
        h1, h2, h3 = st.columns([4.5, 1.5, 1.5])
        h1.markdown("**Product Name**")
        h2.markdown("**Unit Price**")
        h3.markdown("**Qty**")
        st.divider()

        selected_items = []
        for idx_row, (pid, pname, price, avail_qty) in enumerate(rows):
            c1, c2, c3 = st.columns([4.5, 1.5, 1.5])
            c1.write(pname)
            c2.write(price)

            if avail_qty is not None and avail_qty <= 0:
                c3.caption("Out of stock")
                qty = 0
            else:
                qty = c3.number_input(
                    "Qty",
                    min_value=0,
                    max_value=avail_qty,
                    value=0,
                    step=1,
                    key=f"qty_{msg_idx}_{idx_row}",
                    label_visibility="collapsed",
                )

            selected_items.append({
                "product_id": pid,
                "product_name": pname,
                "quantity": int(qty),
            })

        st.write("")
        if st.button("🛒 Add Selected to Cart", key=f"btn_bulk_{msg_idx}", type="primary"):
            add_selected_to_cart(selected_items)
    else:
        st.markdown("\n".join(lines[table_start:table_end]))

    after_text = "\n".join(lines[table_end:]).strip()
    if after_text:
        st.markdown(after_text)

    render_bill_download(content, msg_idx)


for idx, msg in enumerate(st.session_state.messages):
    with st.chat_message(msg["role"]):
        if msg["role"] == "assistant":
            render_message(msg["content"], idx)
        else:
            st.markdown(msg["content"])

if prompt := st.chat_input("Ask BlushBot about products, place an order, check FAQs, or escalate an issue..."):
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        with st.spinner("Thinking..."):
            try:
                res = requests.post(
                    f"{BACKEND_URL}/chat",
                    json={"session_id": st.session_state.session_id, "message": prompt},
                    timeout=90,
                )
                if res.ok:
                    reply = res.json().get("reply", "Sorry, something went wrong.")
                else:
                    detail = (
                        res.json().get("detail", res.text)
                        if "application/json" in res.headers.get("content-type", "")
                        else res.text
                    )
                    reply = f"Server error (HTTP {res.status_code}): {detail}"
            except Exception as e:
                reply = f"Connection error: {e}"

    st.session_state.messages.append({"role": "assistant", "content": reply})
    st.rerun()
