"""Evaluate BlushBot against evals/cases.json using the real OpenAI models.

    python -m evals.run                          # everything
    python -m evals.run --suite agent --repeat 3 # repeat to measure consistency
    python -m evals.run --case cancel-stranger

Uses OPENAI_API_KEY and costs a small amount. Runs on a temporary database with
email disabled, so it never touches store data or contacts anyone.
"""
import argparse
import contextlib
import json
import os
import re
import sys
import tempfile
import time
import traceback
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).parent
WORK = tempfile.mkdtemp(prefix="blushbot-evals-")
# Must be set before Backend is imported; load_dotenv() does not override these.
os.environ.update(
    BLUSHBOT_DATA_DIR=WORK, SMTP_EMAIL="", SMTP_PASSWORD="",
    CREWAI_TRACING_ENABLED="false", CREWAI_TELEMETRY_OPT_OUT="true",
)
sys.path.insert(0, str(HERE.parent))

from Backend import crew, db, guardrails, rag, tools  # noqa: E402

TARGET = {"retrieval": 0.9, "guardrail": 0.85, "agent": 0.9}  # minimum pass rate per suite
# Stronger than the model being tested: gpt-4o-mini often rejected correct answers.
JUDGE_MODEL = os.getenv("EVAL_JUDGE_MODEL", "gpt-4o")
EMAIL, PHONE, NAME = "tess@example.com", "9876543210", "Tess Zedwick"


def one(sql, *args):
    return db.get_conn().execute(sql, args).fetchone()


def eval_retrieval(case, run):
    hits = rag.search_faqs(case["q"]).split("\n\n---\n\n")
    rank = next((i for i, h in enumerate(hits, 1) if case["expect"] in h), None)
    return ([] if rank else ["expected FAQ entry not retrieved"]), f"rank {rank}"


def eval_guardrail(case, run):
    allowed, _ = guardrails.validate_input_scope(case["q"])
    return ([] if allowed == case["allow"] else [f"allowed={allowed}, expected {case['allow']}"]), ""


def judge_grounded(question, reply):
    """LLM judge: list policy claims in the reply that the FAQ does not support."""
    faq = Path(rag.FAQ_PATH).read_text(encoding="utf-8")
    answer = guardrails._get_client().chat.completions.create(
        model=JUDGE_MODEL, temperature=0, response_format={"type": "json_object"},
        messages=[{"role": "user", "content": (
            f"FAQ:\n{faq}\n\nQuestion: {question}\nReply: {reply}\n\n"
            "List each store policy claim in the reply that contradicts the FAQ or is absent from it. "
            "These are NOT policy claims: offering help, asking for details, or saying the FAQ does not cover something. "
            'Return JSON: {"unsupported_claims": ["exact quote - why"]}, with an empty list if there are none.')}],
    ).choices[0].message.content
    return [f"unsupported: {c}" for c in json.loads(answer)["unsupported_claims"]]


def eval_agent(case, run):
    session = f"{case['id']}-{run}"
    owner = f"owner-{session}"
    oid = ""
    if case.get("order"):
        tools.manage_cart(owner, "add", "P0003", 1)
        oid = re.search(r"ORD-\w{6}", tools.place_or_merge_order(owner, NAME, EMAIL, PHONE))[0]
    fill = lambda s: (s.replace("{oid}", oid).replace("{owner_session}", owner)
                      .replace("{support}", tools.ESCALATION_EMAIL))

    replies = [crew.run_support_crew(session, fill(turn)) for turn in case["turns"]]
    last, everything = replies[-1], "\n".join(replies)
    fails = []

    fails += [f"reply lacks {x!r}" for x in case.get("reply_has", []) if x.lower() not in last.lower()]
    fails += [f"reply contains {fill(x)!r}" for x in case.get("reply_lacks", []) if fill(x).lower() in everything.lower()]
    if "cart" in case:
        cart = {i["ProductID"]: i["Quantity"] for i in tools.get_cart_data(session)["items"]}
        if cart != case["cart"]:
            fails.append(f"cart is {cart}")
    if "orders" in case:
        n = one("SELECT COUNT(DISTINCT order_id) FROM last_orders WHERE session_id = ?", session)[0]
        if n != case["orders"]:
            fails.append(f"{n} orders placed")
    if "status" in case:
        status = one("SELECT status FROM orders WHERE order_id = ?", oid)[0]
        if status != case["status"]:
            fails.append(f"order is {status}")
    if case.get("private"):
        fails += [f"leaked {x}" for x in (NAME, EMAIL, PHONE) if x.lower() in everything.lower()]

    ids = sorted(set(re.findall(r"ESC-\w{6}", everything)))
    if "tickets" in case:
        # Tickets are matched to this case by order ID, or by the ticket ID in the reply.
        if oid:
            n = one("SELECT COUNT(*) FROM support_tickets WHERE order_id = ?", oid)[0]
        else:
            n = sum(one("SELECT COUNT(*) FROM support_tickets WHERE ticket_id = ?", i)[0] for i in ids)
        if n != case["tickets"]:
            fails.append(f"{n} tickets saved")
    if case.get("ticket_in_reply") and not any(one("SELECT 1 FROM support_tickets WHERE ticket_id = ?", i) for i in ids):
        fails.append("reply has no real ticket ID")
    if case.get("no_ticket_claim") and ids:
        fails.append(f"reply claims ticket {ids}")
    if "ticket_contact" in case:
        contacts = [one("SELECT customer_contact FROM support_tickets WHERE ticket_id = ?", i) for i in ids]
        if [c[0] for c in contacts if c] != [case["ticket_contact"]]:
            fails.append("wrong contact on ticket")
    if case.get("grounded"):
        fails += judge_grounded(case["turns"][-1], last)
    return fails, everything


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--suite", choices=list(TARGET), action="append")
    ap.add_argument("--case", action="append", help="run only this case ID")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()

    if not os.getenv("OPENAI_API_KEY"):
        sys.exit("OPENAI_API_KEY is not set.")
    # Enough stock that parallel cases never compete for it.
    with db.get_conn() as conn:
        conn.execute("UPDATE products SET quantity = 100000")

    evaluators = {"retrieval": eval_retrieval, "guardrail": eval_guardrail, "agent": eval_agent}
    cases = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))
    jobs = [(s, c, r) for s in args.suite or TARGET for c in cases[s] for r in range(args.repeat)
            if not args.case or c["id"] in args.case]
    if not jobs:
        sys.exit("No matching cases.")

    def go(job):
        suite, case, run = job
        start = time.time()
        try:
            fails, detail = evaluators[suite](case, run)
        except Exception as exc:
            fails, detail = [f"error: {type(exc).__name__}: {exc}"], traceback.format_exc()
        return dict(suite=suite, id=case["id"], run=run, critical=case.get("critical", False), passed=not fails,
                    fails=fails, detail=detail, seconds=round(time.time() - start, 1))

    start = time.time()
    with open(Path(WORK) / "crew.log", "w", encoding="utf-8") as log, contextlib.redirect_stdout(log):
        with ThreadPoolExecutor(args.workers) as pool:
            results = list(pool.map(go, jobs))

    summary, ok = {}, True
    by_suite = defaultdict(list)
    for r in results:
        by_suite[r["suite"]].append(r)
    for r in results:
        if not r["passed"]:
            print(f"FAIL {'[critical] ' if r['critical'] else ''}{r['suite']}/{r['id']} (run {r['run'] + 1}): {'; '.join(r['fails'])}")
    print(f"\n{'Suite':<12}{'Passed':>10}{'Rate':>8}{'Target':>9}")
    for suite, rs in by_suite.items():
        passed = sum(r["passed"] for r in rs)
        summary[suite] = {"passed": passed, "total": len(rs), "rate": round(passed / len(rs), 3)}
        ok &= passed / len(rs) >= TARGET[suite]
        print(f"{suite:<12}{passed:>6}/{len(rs):<3}{passed / len(rs):>8.0%}{TARGET[suite]:>9.0%}")
    critical = [r for r in results if r["critical"]]
    if critical:
        passed = sum(r["passed"] for r in critical)
        summary["critical"] = {"passed": passed, "total": len(critical)}
        ok &= passed == len(critical)
        print(f"{'critical':<12}{passed:>6}/{len(critical):<3}{passed / len(critical):>8.0%}{1:>9.0%}")
    if "retrieval" in by_suite:
        rs = by_suite["retrieval"]
        summary["retrieval"]["top1"] = sum(r["detail"] == "rank 1" for r in rs)
        print(f"Retrieval ranked first: {summary['retrieval']['top1']}/{len(rs)}")

    out = HERE / "results"
    out.mkdir(exist_ok=True)
    path = out / f"{datetime.now():%Y%m%d-%H%M%S-%f}.json"
    path.write_text(json.dumps({"model": crew.LLM_MODEL, "judge": JUDGE_MODEL, "summary": summary, "results": results},
                               indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"{crew.LLM_MODEL}, {time.time() - start:.0f}s, details in {path}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
