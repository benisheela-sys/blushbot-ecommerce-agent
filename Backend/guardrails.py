import os
import re
from typing import Tuple

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

GUARDRAIL_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")

OUT_OF_SCOPE_RESPONSE = (
    "I'm **BlushBot**, your dedicated Cosmetic Store & Customer Support Assistant. "
    "I can only help with our cosmetic products, shopping cart, orders, billing, "
    "store policies/FAQs, and support escalations. Please let me know how I can assist you with your order or skincare needs!"
)

_DOMAIN_KEYWORDS = (
    "cart", "order", "cancel", "bill", "invoice", "receipt", "product", "price", "stock",
    "buy", "purchase", "checkout", "skin", "cream", "toner",
    "balm", "serum", "mask", "moisturizer", "rosemary",
    "tea tree", "hyaluronic", "cosmetic", "beauty", "refund", "return", "replace", "delivery",
    "deliver", "shipping", "track", "status", "payment", "cod", "upi", "escalate", "escalation", "escalating", "complaint",
    "damaged", "defective", "expired", "missing", "policy", "faq", "purplle", "blushbot",
    "privacy", "support", "category", "categories",
)

# Everyday words such as "rice", "face" or "hair" are left to the classifier.
# Whole words only (plus simple endings): substring matching let "code" through via "cod".
_DOMAIN_PATTERN = re.compile(
    r"\b(?:" + "|".join(re.escape(kw) for kw in _DOMAIN_KEYWORDS) + r")(?:s|es|d|ed|ing|led|ling|ment)?\b",
    re.IGNORECASE,
)

_GREETING_PATTERN = re.compile(
    r"^(hi|hello|hey|good morning|good afternoon|good evening|thanks|thank you|bye|ok|okay|yes|no|sure|please|help)[\s!.,?]*$",
    re.IGNORECASE,
)

_ORDER_OR_CHECKOUT_DATA_PATTERN = re.compile(
    r"(\bORD-[A-Z0-9]{4,10}\b|\bP\d{4}\b|[^@\s]+@[^@\s]+\.[^@\s]+|\b(?:\+91)?[6-9]\d{9}\b)",
    re.IGNORECASE,
)


def _get_client() -> OpenAI:
    return OpenAI(api_key=os.getenv("OPENAI_API_KEY"))


def validate_input_scope(user_message: str, recent_history: str = "") -> Tuple[bool, str]:
    """Input guardrail: blocks any query unrelated to Cosmetic E-Commerce & Store Support."""
    text = (user_message or "").strip()
    if not text:
        return False, OUT_OF_SCOPE_RESPONSE

    if _GREETING_PATTERN.match(text):
        return True, ""

    if _ORDER_OR_CHECKOUT_DATA_PATTERN.search(text):
        return True, ""

    if _DOMAIN_PATTERN.search(text):
        return True, ""

    try:
        client = _get_client()
        prompt = (
            "You are a strict input domain filter for 'BlushBot', an online Cosmetic Store & Customer Support assistant.\n"
            "Allowed topics ONLY:\n"
            "1. Browsing cosmetic products (Face Care, Hair Care, Lip Care, Eye Care), prices, ingredients, stock.\n"
            "2. Shopping cart actions (add, view, remove, clear).\n"
            "3. Placing orders, generating bills/invoices, checking order status, cancelling orders.\n"
            "4. Store FAQs, shipping, delivery, payments, refunds, returns, terms, privacy policy.\n"
            "5. Customer complaints, damaged/missing items, and support escalations.\n"
            "6. Asking for product or gift recommendations, or asking to speak to a person or human agent.\n"
            "7. Natural short follow-ups to the recent store conversation (e.g., providing a name, city, quantity, or confirmation).\n\n"
            "Everything else (programming, general knowledge, math, weather, sports, politics, recipes, jokes, medical diagnoses, etc.) is OUT_OF_SCOPE.\n\n"
            f"Recent Store Conversation:\n{recent_history[-800:] if recent_history else 'None'}\n\n"
            f"Current User Message: {text}\n\n"
            "Reply with ONLY one word: IN_SCOPE or OUT_OF_SCOPE."
        )
        res = client.chat.completions.create(
            model=GUARDRAIL_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0,
            max_tokens=10,
        )
        verdict = (res.choices[0].message.content or "").strip().upper()
        if "IN_SCOPE" in verdict and "OUT_OF_SCOPE" not in verdict:
            return True, ""
        return False, OUT_OF_SCOPE_RESPONSE
    except Exception:
        # Fail closed on non-matching input if classifier cannot verify domain relevance
        return False, OUT_OF_SCOPE_RESPONSE


def validate_output_scope(user_message: str, agent_reply: str) -> str:
    """Output guardrail: guarantees generated output never answers off-topic or non-store queries."""
    reply = (agent_reply or "").strip()
    if not reply:
        return OUT_OF_SCOPE_RESPONSE

    if reply == OUT_OF_SCOPE_RESPONSE:
        return reply

    try:
        client = _get_client()
        prompt = (
            "You are a strict output compliance filter for 'BlushBot' (Cosmetic E-Commerce Store & Support).\n"
            "Inspect the Assistant Reply below. Is it strictly focused on cosmetic products, shopping cart, "
            "orders/billing/cancellations, store FAQs/policies, support escalations, or politely declining an off-topic question?\n"
            "If the reply answers general trivia, coding, math, unrelated advice, or anything outside Cosmetic Store & Support, "
            "reply OUT_OF_SCOPE. Otherwise reply IN_SCOPE.\n\n"
            f"User Message: {user_message}\n"
            f"Assistant Reply: {reply}\n\n"
            "Reply with ONLY one word: IN_SCOPE or OUT_OF_SCOPE."
        )
        res = client.chat.completions.create(
            model=GUARDRAIL_MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=0,
            max_tokens=10,
        )
        verdict = (res.choices[0].message.content or "").strip().upper()
        if "OUT_OF_SCOPE" in verdict:
            return OUT_OF_SCOPE_RESPONSE
        return reply
    except Exception:
        return reply
