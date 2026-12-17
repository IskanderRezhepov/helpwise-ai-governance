"""Route uncertain tickets and sample confident recommendations."""
import random

import audit

SPOT_CHECK_RATE = 0.05
DECISIONS = ("confirm", "override", "resolved", "needs_more_info", "escalated")


def init(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS review_queue (
        id INTEGER PRIMARY KEY, ticket_id INTEGER NOT NULL, reason TEXT NOT NULL,
        status TEXT DEFAULT 'waiting', reviewer TEXT, reviewer_decision TEXT,
        reviewer_reason TEXT, created_at TEXT, reviewed_at TEXT)""")


def route(article, score, threshold):
    if not article or score < threshold:
        return "low_similarity"
    if random.random() < SPOT_CHECK_RATE:
        return "spot_check"
    return None


def enqueue(conn, ticket_id, reason):
    pending = conn.execute(
        "UPDATE review_queue SET reason=? WHERE ticket_id=? AND status='waiting'",
        (reason, ticket_id),
    )
    if not pending.rowcount:
        conn.execute("INSERT INTO review_queue(ticket_id,reason,created_at) VALUES (?,?,?)",
                     (ticket_id, reason, audit.now()))


def decide(conn, queue_id, decision, reason, reviewer):
    if decision not in DECISIONS or not isinstance(reason, str) or not reason.strip():
        return {"error": "Valid decision and written reason required"}, 400
    conn.execute("BEGIN IMMEDIATE")
    item = conn.execute("SELECT * FROM review_queue WHERE id=?", (queue_id,)).fetchone()
    if not item:
        return {"error": "Unknown review"}, 404
    if item["status"] != "waiting":
        return {"error": "Already reviewed"}, 409
    ticket_id = item["ticket_id"]
    reason = reason.strip()
    conn.execute("""UPDATE review_queue SET status='reviewed',reviewer=?,reviewer_decision=?,
                    reviewer_reason=?,reviewed_at=? WHERE id=?""",
                 (reviewer, decision, reason, audit.now(), queue_id))
    if decision != "confirm":
        status = "escalated" if decision == "override" else decision
        conn.execute("UPDATE tickets SET status=? WHERE id=?", (status, ticket_id))
    audit.append(conn, ticket_id, "human_review", decision, reason, "reviewed", reviewer)
    return {"queue_id": queue_id, "status": "reviewed", "decision": decision}, 200
