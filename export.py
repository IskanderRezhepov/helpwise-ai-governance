"""Build a JSON response scoped to the authenticated student."""
import audit


def export_user(conn, actor, user_id):
    if actor != user_id:
        return {"error": "Own data only"}, 403
    tickets = [dict(row) for row in conn.execute(
        "SELECT * FROM tickets WHERE user_id=? ORDER BY id", (actor,)
    )]
    feedback = [{"ticket_id": t["id"], "outcome": t["feedback"]}
                for t in tickets if t["feedback"]]
    reviews = [dict(row) for row in conn.execute("""
        SELECT r.ticket_id,r.reason,r.status,r.reviewer_decision,r.reviewer_reason,r.reviewed_at
        FROM review_queue r JOIN tickets t ON t.id=r.ticket_id
        WHERE t.user_id=? ORDER BY r.id""", (actor,))]
    history = [dict(row) for row in conn.execute("""
        SELECT decision_id,ticket_hash,created_at,model_version,event_type,output,
               confidence,reason,review_status FROM decision_audit_log
        WHERE subject_hash=? ORDER BY decision_id""", (audit.pseudonym(conn, "user", actor),))]
    for ticket in tickets:
        ticket["ticket_hash"] = audit.pseudonym(conn, "ticket", ticket["id"])
    return dict(user_id=actor, format="JSON", tickets=tickets, feedback=feedback,
                review_history=reviews, decision_history=history), 200
