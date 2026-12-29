"""Print saved support tickets, newest first.

Usage: python -m Backend.list_tickets [--unsent]
"""
import sys

from Backend.db import get_conn


def main() -> None:
    where = "WHERE email_sent = 0" if "--unsent" in sys.argv[1:] else ""
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM support_tickets {where} ORDER BY created_at DESC, rowid DESC"
        ).fetchall()
    for r in rows:
        print(f"{r['ticket_id']}  {r['created_at']}  {'emailed' if r['email_sent'] else 'EMAIL NOT SENT'}")
        print(f"  Order: {r['order_id'] or '-'}  Customer: {r['customer_name'] or '-'} ({r['customer_contact'] or '-'})")
        print(f"  Issue: {r['issue_summary']}")
    print(f"{len(rows)} ticket(s)")


if __name__ == "__main__":
    main()
