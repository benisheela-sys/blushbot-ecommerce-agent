import os
import re
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from Backend.crew import run_support_crew, save_history, get_session_messages
from Backend.tools import set_cart_items_bulk, get_cart_data, clear_session_cart, has_order_access, OUTPUT_DIR

app = FastAPI(title="Cosmetic E-Commerce Support Agent API")


class ChatRequest(BaseModel):
    session_id: str
    message: str


class BulkCartItem(BaseModel):
    product_id: str
    product_name: str = ""
    quantity: int = 0


class BulkCartRequest(BaseModel):
    session_id: str
    items: list[BulkCartItem]


@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.get("/history/{session_id}")
def fetch_history(session_id: str):
    return {"messages": get_session_messages(session_id)}


@app.get("/cart/{session_id}")
def fetch_cart(session_id: str):
    return get_cart_data(session_id)


@app.delete("/cart/{session_id}")
def clear_cart_endpoint(session_id: str):
    try:
        reply = clear_session_cart(session_id)
        save_history(session_id, "USER", "Cleared Cart")
        save_history(session_id, "AGENT", reply)
        return {"reply": reply}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to clear cart: {str(e)}")


@app.get("/bill/{order_id}")
def download_bill(order_id: str, session_id: str):
    cleaned = order_id.strip().upper()
    if not re.match(r"^[A-Z0-9\-]+$", cleaned):
        raise HTTPException(status_code=400, detail="Invalid Order ID")
    # 404 rather than 403, so valid Order IDs cannot be discovered.
    if not has_order_access(session_id, cleaned):
        raise HTTPException(status_code=404, detail="Bill not found")
    bill_path = os.path.join(OUTPUT_DIR, f"{cleaned}.xlsx")
    if not os.path.exists(bill_path):
        raise HTTPException(status_code=404, detail="Bill not found")
    return FileResponse(
        path=bill_path,
        filename=f"{cleaned}.xlsx",
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@app.post("/chat")
def chat_endpoint(req: ChatRequest):
    try:
        reply = run_support_crew(req.session_id, req.message)
        return {"reply": reply}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Agent error: {str(e)}")


@app.post("/cart/add_bulk")
def bulk_add_to_cart(req: BulkCartRequest):
    try:
        items_payload = [item.model_dump() for item in req.items]
        reply = set_cart_items_bulk(session_id=req.session_id, items=items_payload)
        summary = ", ".join(
            f"{i.product_name or i.product_id} x{i.quantity}" for i in req.items if i.quantity > 0
        )
        save_history(req.session_id, "USER", f"Added to Cart: {summary or 'None'}")
        save_history(req.session_id, "AGENT", reply)
        return {"reply": reply}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to update cart: {str(e)}")