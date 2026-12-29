import os
import re
import threading

from crewai import Agent, Crew, Process, Task
from crewai.tools import tool
from dotenv import load_dotenv

from Backend.db import (
    save_history,
    get_session_history,
    get_session_messages,
    get_long_term_memory,
)
from Backend.guardrails import (
    validate_input_scope,
    validate_output_scope,
    OUT_OF_SCOPE_RESPONSE,
)
from Backend import tools as store_tools
from Backend import rag as store_rag

load_dotenv()

LLM_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")


# ---------------------------------------------------------------------------
# CrewAI Tools (built per request)
# ---------------------------------------------------------------------------

def build_tools(session_id: str, ticket_ids: list | None = None):
    """Return (order_tools, support_tools) bound to one session.

    IDs of any support tickets created are appended to ticket_ids; at most one per call.

    The session ID is fixed here rather than chosen by the model, so a customer
    cannot talk the agent into acting on someone else's session.
    """

    ticket_ids = [] if ticket_ids is None else ticket_ids
    escalation_lock = threading.Lock()

    @tool("search_products")
    def search_products_tool(query: str = "", category: str = "") -> str:
        """Search live store.db cosmetic inventory by product name or category (Face Care, Hair Care, Lip Care, Eye Care)."""
        return store_tools.search_products(query=query, category=category)

    @tool("manage_cart")
    def manage_cart_tool(action: str, product_id: str = "", quantity: int = 1) -> str:
        """Handle the current customer's cart in store.db. action must be one of: view, add, remove, clear."""
        return store_tools.manage_cart(
            session_id=session_id,
            action=action,
            product_id=product_id,
            quantity=quantity,
        )

    @tool("place_or_merge_order")
    def place_or_merge_order_tool(customer_name: str, email: str, phone: str) -> str:
        """Finalize the current cart in store.db, validate 10-digit Indian phone and email, deduct stock, generate .xlsx bill, and send confirmation email."""
        return store_tools.place_or_merge_order(
            session_id=session_id,
            customer_name=customer_name,
            email=email,
            phone=phone,
        )

    @tool("cancel_order")
    def cancel_order_tool(order_id: str, contact: str) -> str:
        """Cancel a Confirmed order and restore stock. ONLY when the customer explicitly asks to cancel; NEVER for a return, replacement, refund, or a damaged, wrong, expired or missing item (use escalate_complaint). contact must be the checkout email or mobile number the customer gave; never guess it."""
        return store_tools.cancel_order(order_id=order_id, contact=contact, session_id=session_id)

    @tool("check_order_status")
    def check_order_status_tool(order_id: str, contact: str) -> str:
        """Get order status, items, total and delivery ETA. Needs the Order ID and contact: the checkout email or mobile number the customer gave; never guess it."""
        return store_tools.check_order_status(order_id=order_id, contact=contact, session_id=session_id)

    @tool("search_store_faqs")
    def search_store_faqs_tool(question: str) -> str:
        """Retrieve official store FAQs, cancellation rules, refund timelines, return eligibility, privacy policy, and terms strictly from Backend/Data/FAQ_Questions.txt."""
        return store_rag.search_faqs(question=question)

    @tool("escalate_complaint")
    def escalate_complaint_tool(
        issue_summary: str,
        order_id: str = "",
        contact: str = "",
        customer_name: str = "",
    ) -> str:
        """Email a complaint, or a return, replacement or refund request, to the support team and get a Ticket ID. order_id is optional: leave it empty if the customer gave none. contact is required: the email or mobile number the customer typed in this chat (the checkout one if order_id is given). Never guess it or use the store's address."""
        with escalation_lock:  # the model can call this tool twice in parallel
            if ticket_ids:
                return f"Already escalated. Ticket ID: {ticket_ids[0]}. Do not create another ticket for this message."
            typed = "\n".join(m["content"] for m in get_session_messages(session_id) if m["role"] == "user")
            if not store_tools.contact_in_text(contact, typed):
                # The model guessed or garbled it: use what the customer really typed, if anything.
                contact = store_tools.find_contact(typed)
            if not order_id.strip():
                # The model sometimes forgets the order the customer named.
                order_id = store_tools.find_owned_order(typed, contact)
            reply = store_tools.escalate_complaint(
                issue_summary=issue_summary,
                order_id=order_id,
                customer_email=contact,
                customer_name=customer_name,
            )
            ticket_ids.extend(re.findall(r"Ticket ID: (ESC-[A-F0-9]{6})", reply))
            return reply

    order_tools = [
        search_products_tool,
        manage_cart_tool,
        place_or_merge_order_tool,
        cancel_order_tool,
        check_order_status_tool,
    ]
    support_tools = [search_store_faqs_tool, escalate_complaint_tool, check_order_status_tool]
    return order_tools, support_tools


# ---------------------------------------------------------------------------
# Multi-Agent Definitions
# ---------------------------------------------------------------------------

def build_agents(session_id: str, ticket_ids: list | None = None):
    order_tools, support_tools = build_tools(session_id, ticket_ids)

    order_agent = Agent(
        role="Order Agent",
        goal=(
            "Handle all Cart Queries (view, add, remove, clear) and Order Queries "
            "(product discovery, stock lookup, order placement/billing, order status tracking, and cancellations) "
            "accurately using Backend/Data/store.db."
        ),
        backstory=(
            "You are the dedicated Order Specialist for BlushBot Cosmetic Store. "
            "You always check live inventory and cart records in store.db before answering. "
            "Before finalizing a bill, ensure you have Customer Name, Email ID, and a valid 10-digit Indian Mobile Number (starting with 6-9). "
            "You strictly refuse any non-cosmetic or off-topic requests."
        ),
        llm=LLM_MODEL,
        tools=order_tools,
        verbose=True,
        allow_delegation=False,
    )

    support_agent = Agent(
        role="Support Agent",
        goal=(
            "Answer policy and FAQ questions strictly using Backend/Data/FAQ_Questions.txt via RAG, "
            "and handle customer escalations warmly with positive feedback while sending escalation emails to beni.sheela@gmail.com."
        ),
        backstory=(
            "You are the Customer Support Specialist for BlushBot Cosmetic Store. "
            "For FAQ and policy queries, you ONLY use facts retrieved from Backend/Data/FAQ_Questions.txt and never invent external policies. "
            "When a customer raises an escalation or complaint, you respond with warm, positive feedback and call escalate_complaint "
            "to email full details to beni.sheela@gmail.com. You strictly refuse any unrelated questions."
        ),
        llm=LLM_MODEL,
        tools=support_tools,
        verbose=True,
        allow_delegation=False,
    )

    return order_agent, support_agent


def run_support_crew(session_id: str, user_message: str) -> str:
    """Execute the multi-agent CrewAI pipeline with Input/Output guardrails and History.txt memory."""
    recent_session_ctx = get_session_history(session_id, limit=10)
    long_term_ctx = get_long_term_memory(session_id, max_entries=25)

    # 1. Persist user message immediately (store.db + Backend/Data/History.txt)
    save_history(session_id, "USER", user_message)

    # 2. Input Guardrail Filter
    is_allowed, refusal = validate_input_scope(user_message, recent_history=recent_session_ctx)
    if not is_allowed:
        save_history(session_id, "AGENT", refusal)
        return refusal

    # 3. Build Multi-Agent Crew (Order Agent + Support Agent)
    ticket_ids: list = []
    order_agent, support_agent = build_agents(session_id, ticket_ids)
    typed = "\n".join(m["content"] for m in get_session_messages(session_id) if m["role"] == "user")
    known_contact = store_tools.find_contact(typed)
    contact_note = (
        f"Contact the customer has already given in this chat (do not ask for it again): {known_contact}\n\n"
        if known_contact else ""
    )

    task = Task(
        description=(
            f"Long-Term Memory (from Backend/Data/History.txt):\n"
            f"{long_term_ctx or 'No prior history.'}\n\n"
            f"Current Session Conversation:\n"
            f"{recent_session_ctx or 'New session.'}\n\n"
            f"Latest Customer Message:\n"
            f"{user_message}\n\n"
            f"{contact_note}"
            "Instructions:\n"
            "- A question about store policy (refund times, what can be returned, payments, delivery) only needs an answer from "
            "the FAQ. Answer it directly and do NOT ask for an Order ID or contact details first; offer further help afterwards. "
            "This includes 'can I return this because...' questions: if the FAQ says the reason is not eligible, say so clearly.\n"
            "- Delegate to **Order Agent** for product browsing, cart queries (view/add/remove/clear), "
            "order placement/billing, order tracking, or order cancellation using store.db.\n"
            "- Delegate to **Support Agent** for store policies/FAQs (strictly grounded ONLY in Backend/Data/FAQ_Questions.txt) "
            "or for escalations/complaints (respond with positive feedback and send email to beni.sheela@gmail.com).\n"
            "- A return, replacement, refund, or a damaged, wrong, expired or missing product is NOT a cancellation: never cancel "
            "the order for it. Delegate to **Support Agent**. For a general question, answer from the FAQ. To raise the request, "
            "once the customer has given the Order ID, contact and problem, the Support Agent must call `escalate_complaint` "
            "and the reply must include the Ticket ID it returned. Never invent a Ticket ID or say a request was sent without one.\n"
            "- Raising a complaint or support request needs the customer's own email or mobile number, even without an Order ID. "
            "If they have not given one, ask for it before escalating. An Order ID is optional for complaints: never insist on one. The support address is never the customer's contact.\n"
            "- To track, cancel, or escalate about an order, the customer must have given both the Order ID and the checkout "
            "email or mobile number in this conversation. Pass both on when delegating. If either is missing, ask for it; "
            "never guess it, and never reveal order details the tools did not return.\n"
            "- Never answer questions unrelated to the cosmetic store or customer support.\n"
            "- Whenever reporting order status or order cancellation details, ALWAYS report the exact `Status` value returned by the database tool (`check_order_status` or `cancel_order`) from the `status` column—never copy an older status from chat history.\n"
            "- If an order's `Status` is `Cancelled`, NEVER include a future expected delivery date.\n"
        ),
        expected_output=(
            "A clear, helpful, well-formatted Markdown response addressing the customer's cosmetic store "
            "cart, order, FAQ, or escalation request."
        ),
    )

    crew = Crew(
        agents=[order_agent, support_agent],
        tasks=[task],
        process=Process.hierarchical,
        manager_llm=LLM_MODEL,
        verbose=True,
    )

    result = crew.kickoff()
    raw_reply = str(result).strip()

    # 4. Output Guardrail Filter
    final_reply = validate_output_scope(user_message, raw_reply)

    # The model sometimes drops the ticket ID, which the customer needs to follow up.
    missing = [t for t in ticket_ids if t not in final_reply]
    if missing:
        final_reply += f"\n\n**Ticket ID:** {', '.join(missing)}"

    # 5. Persist final agent reply (store.db + Backend/Data/History.txt)
    save_history(session_id, "AGENT", final_reply)
    return final_reply
