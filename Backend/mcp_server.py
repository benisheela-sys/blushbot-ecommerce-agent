import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv
from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from Backend.db import init_db
from Backend import tools as store_tools
from Backend import rag as store_rag

load_dotenv()
init_db()

mcp = FastMCP("BlushBot MCP Server")


@mcp.custom_route("/health", methods=["GET"])
async def health_check(request: Request) -> JSONResponse:
    return JSONResponse({"status": "healthy", "service": "blushbot-mcp"}, status_code=200)


@mcp.tool
def search_products(query: str = "", category: str = "") -> str:
    """Search BlushBot live cosmetic inventory in store.db by product name or category."""
    return str(store_tools.search_products(query=query, category=category))


@mcp.tool
def manage_cart(session_id: str, action: str, product_id: str = "", quantity: int = 1) -> str:
    """Manage a customer's session cart in store.db (view, add, remove, clear)."""
    return str(
        store_tools.manage_cart(
            session_id=session_id,
            action=action,
            product_id=product_id,
            quantity=quantity,
        )
    )


@mcp.tool
def place_or_merge_order(session_id: str, customer_name: str, email: str, phone: str) -> str:
    """Validate customer details, deduct stock in store.db, generate .xlsx invoice, and email confirmation."""
    return str(
        store_tools.place_or_merge_order(
            session_id=session_id,
            customer_name=customer_name,
            email=email,
            phone=phone,
        )
    )


@mcp.tool
def cancel_order(order_id: str, contact: str) -> str:
    """Cancel a Confirmed order and restore stock. contact is the email or phone used at checkout."""
    return str(store_tools.cancel_order(order_id=order_id, contact=contact))


@mcp.tool
def check_order_status(order_id: str, contact: str) -> str:
    """Look up order status by Order ID plus contact (email or phone used at checkout), and calculate 2-3 business working day ETA."""
    return str(store_tools.check_order_status(order_id=order_id, contact=contact))


@mcp.tool
def search_store_faqs(question: str) -> str:
    """Search official policies and FAQs strictly from Backend/Data/FAQ_Questions.txt."""
    return str(store_rag.search_faqs(question=question))


@mcp.tool
def escalate_complaint(
    issue_summary: str,
    order_id: str = "",
    customer_email: str = "",
    customer_name: str = "",
) -> str:
    """Send a complaint to support. customer_email is required: the customer's own email or mobile number."""
    return str(
        store_tools.escalate_complaint(
            issue_summary=issue_summary,
            order_id=order_id,
            customer_email=customer_email,
            customer_name=customer_name,
        )
    )


if __name__ == "__main__":
    port = int(os.getenv("MCP_PORT", "8002"))
    mcp.run(transport="http", host="0.0.0.0", port=port)