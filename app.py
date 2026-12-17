"""HelpWise AI: educational prototype for SISE Unit 10 governance homework.

NOT a production IT-support system. The model recommends only approved articles;
uncertain or failed cases go to a human review queue.
"""
import json
import os
import secrets
import sqlite3
from math import isfinite
from pathlib import Path

import numpy as np
from flask import Flask, jsonify, render_template, request, g

import audit
import review
from audit import now
from export import export_user

ROOT = Path(__file__).parent
DATABASE = Path(os.environ.get("HELPWISE_DB", str(ROOT / "helpwise10.db")))

SIMILARITY_THRESHOLD = 0.70  # Illustrative; validate before any real deployment.
METRIC_LIMITS = {
    "accuracy": 0.75,
    "wrong_high_confidence": 0.10,
    "escalation": 0.40,
    "feedback_coverage": 0.60,
}

app = Flask(__name__)
_model = None
_vectors = None
_article_ids = None


def db():
    conn = sqlite3.connect(DATABASE)
    conn.execute("PRAGMA recursive_triggers=ON")
    conn.row_factory = sqlite3.Row
    return conn


TOKENS = {secrets.token_urlsafe(24): name for name in ("student-001", "student-002", "reviewer")}


@app.before_request
def authenticate():
    if request.endpoint in (None, "home", "health", "static", "dashboard"):
        return
    auth = request.authorization
    g.actor = TOKENS.get(auth.token) if auth and auth.type == "bearer" else None
    if not g.actor:
        return jsonify(error="Enter a valid demo token"), 401
    if request.endpoint in ("get_review_queue", "decide_review", "get_audit",
                            "evaluate_demo", "recover_demo") and g.actor != "reviewer":
        return jsonify(error="Reviewer access required"), 403


def init_db():
    with db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS articles (
                id INTEGER PRIMARY KEY, category TEXT NOT NULL, title TEXT NOT NULL,
                content TEXT NOT NULL, approved INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS tickets (
                id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL,
                description TEXT NOT NULL, category TEXT NOT NULL, status TEXT NOT NULL,
                article_id INTEGER, similarity REAL, feedback TEXT,
                created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS evaluations (
                id INTEGER PRIMARY KEY AUTOINCREMENT, period TEXT NOT NULL,
                accuracy REAL NOT NULL, wrong_high_confidence REAL NOT NULL,
                escalation REAL NOT NULL, feedback_coverage REAL NOT NULL,
                alarm INTEGER NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, detail TEXT NOT NULL,
                acknowledged INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

            INSERT OR IGNORE INTO settings VALUES ('degraded', '0');
            """
        )
        audit.init(conn)
        review.init(conn)
        count = conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
        if not count:
            seed = json.loads((ROOT / "knowledge_base.json").read_text(encoding="utf-8"))
            conn.executemany(
                "INSERT INTO articles(id,category,title,content,approved) VALUES (?,?,?,?,1)",
                [(a["id"], a["category"], a["title"], a["content"]) for a in seed],
            )


def degraded():
    with db() as conn:
        return conn.execute("SELECT value FROM settings WHERE key='degraded'").fetchone()[0] == "1"


def set_degraded(flag):
    with db() as conn:
        conn.execute("UPDATE settings SET value=? WHERE key='degraded'", ("1" if flag else "0",))


def load_model():
    global _model
    if _model is None:
        from sentence_transformers import SentenceTransformer

        _model = SentenceTransformer(audit.MODEL_NAME, revision=audit.MODEL_VERSION.split("@")[1])
    return _model


def rebuild_index():
    global _vectors, _article_ids
    with db() as conn:
        rows = conn.execute("SELECT * FROM articles WHERE approved=1 ORDER BY id").fetchall()
    if not rows:
        _vectors, _article_ids = None, []
        return
    texts = [f"{r['category']} {r['title']} {r['content']}" for r in rows]
    _vectors = load_model().encode(texts, normalize_embeddings=True)
    _article_ids = [r["id"] for r in rows]


def retrieve(description):
    if _vectors is None:
        rebuild_index()
    if _vectors is None:
        return None, 0.0
    query = load_model().encode([description], normalize_embeddings=True)[0]
    scores = np.asarray(_vectors) @ query
    i = int(np.argmax(scores))
    return _article_ids[i], float(scores[i])


@app.get("/")
def home():
    return render_template("index.html", decisions=review.DECISIONS, limits=METRIC_LIMITS)


@app.post("/api/tickets")
def create_ticket():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Expected a JSON object"), 400
    user_id = g.actor
    if data.get("user_id", user_id) != user_id:
        return jsonify(error="Own tickets only"), 403
    description = data.get("description")
    description = description.strip() if isinstance(description, str) else ""
    if len(description) < 15:
        return jsonify(error="Please describe the issue in at least 15 characters."), 400

    article_id = score = None
    reason = "degraded_mode"
    if not degraded():
        try:
            article_id, score = retrieve(description)
            if not isfinite(score):
                raise ValueError("Invalid similarity")
            reason = review.route(article_id, score, SIMILARITY_THRESHOLD)
        except Exception:
            article_id = score = None
            reason = "model_unavailable"

    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if degraded():
            reason = "degraded_mode"
        article = None
        if reason in (None, "spot_check"):
            article = conn.execute(
                "SELECT id,title,content FROM articles WHERE id=? AND approved=1", (article_id,)
            ).fetchone()
            if not article:
                reason = "article_unavailable"
        status = "solution_suggested" if article else "escalated"
        ticket_id = conn.execute(
            """INSERT INTO tickets(user_id,description,category,status,article_id,similarity,created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (user_id, description, "IT Support", status, article_id if article else None, score, now()),
        ).lastrowid
        if reason:
            review.enqueue(conn, ticket_id, reason)
        audit.append(conn, ticket_id, "ai_recommendation" if article else "routing",
                     f"article:{article_id}" if article else "human_review",
                     reason or "above_or_at_threshold", "waiting" if reason else "not_required")

    return (
        jsonify(
            ticket_id=ticket_id,
            status=status,
            similarity=score,
            article=dict(article) if article else None,
            notice=reason,
        ),
        201,
    )


@app.post("/api/tickets/<int:ticket_id>/feedback")
def post_feedback(ticket_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Expected a JSON object"), 400
    outcome = data.get("outcome")
    if outcome not in ("helpful", "failed", "contested"):
        return jsonify(error="outcome must be 'helpful', 'failed' or 'contested'"), 400
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        ticket = conn.execute("SELECT status FROM tickets WHERE id=? AND user_id=?",
                              (ticket_id, g.actor)).fetchone()
        if not ticket:
            return jsonify(error="Ticket not found"), 404
        if ticket["status"] != "solution_suggested":
            return jsonify(error="Only tickets with a recommended solution can receive resolution feedback"), 409
        status = "resolved" if outcome == "helpful" else "escalated"
        conn.execute("UPDATE tickets SET feedback=?,status=? WHERE id=?", (outcome, status, ticket_id))
        if outcome != "helpful":
            review.enqueue(conn, ticket_id, outcome)
        pending = conn.execute("SELECT 1 FROM review_queue WHERE ticket_id=? AND status='waiting'",
                               (ticket_id,)).fetchone()
        audit.append(conn, ticket_id, "feedback", status, outcome,
                     "waiting" if pending else "not_required")
    return jsonify(ticket_id=ticket_id, feedback=outcome, status=status)


@app.get("/api/review-queue")
def get_review_queue():
    with db() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT r.*,t.description,t.article_id,t.similarity FROM review_queue r                 JOIN tickets t ON t.id=r.ticket_id WHERE r.status='waiting' ORDER BY r.id"
            ).fetchall()
        ]
    return jsonify(items=rows, count=len(rows))


@app.post("/api/review-queue/<int:queue_id>/decide")
def decide_review(queue_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Expected a JSON object"), 400
    with db() as conn:
        return review.decide(conn, queue_id, data.get("decision"), data.get("reason"), g.actor)


@app.get("/api/audit/<int:ticket_id>")
def get_audit(ticket_id):
    with db() as conn:
        key = audit.pseudonym(conn, "ticket", ticket_id)
        rows = conn.execute("SELECT * FROM decision_audit_log WHERE ticket_hash=? ORDER BY decision_id",
                            (key,))
        return jsonify(entries=[dict(row) for row in rows], chain_valid=audit.verify(conn))


@app.get("/api/users/<user_id>/export")
def export_user_data(user_id):
    with db() as conn:
        return export_user(conn, g.actor, user_id)


def metric_alarms(metrics):
    checks = {
        "accuracy_below_75_percent": metrics["accuracy"] < METRIC_LIMITS["accuracy"],
        "wrong_high_confidence_above_10_percent": metrics["wrong_high_confidence"]
        > METRIC_LIMITS["wrong_high_confidence"],
        "escalation_above_40_percent": metrics["escalation"] > METRIC_LIMITS["escalation"],
        "feedback_coverage_below_60_percent": metrics["feedback_coverage"]
        < METRIC_LIMITS["feedback_coverage"],
    }
    return [name for name, triggered in checks.items() if triggered]


@app.post("/api/demo/evaluate")
def evaluate_demo():
    """Made-up time-series for assignment demonstration; NOT measured AI performance."""
    demo = [
        (1, .92, .04, .21, .88),
        (2, .89, .05, .23, .85),
        (3, .83, .06, .24, .84),
        (4, .68, .14, .43, .78),
        (5, .61, .19, .52, .72),
        (6, .85, .07, .29, .86),
    ]
    with db() as conn:
        conn.execute("DELETE FROM evaluations")
        conn.execute("DELETE FROM alerts")
        for period, accuracy, wrong, escalation, coverage in demo:
            metrics = dict(
                accuracy=accuracy,
                wrong_high_confidence=wrong,
                escalation=escalation,
                feedback_coverage=coverage,
            )
            alarms = metric_alarms(metrics)
            conn.execute(
                """INSERT INTO evaluations(period,accuracy,wrong_high_confidence,escalation,
                   feedback_coverage,alarm,created_at) VALUES (?,?,?,?,?,?,?)""",
                (f"Cycle {period}", accuracy, wrong, escalation, coverage, int(bool(alarms)), now()),
            )
            if alarms:
                conn.execute(
                    "INSERT INTO alerts(detail,created_at) VALUES (?,?)",
                    (f"Cycle {period}: " + ", ".join(alarms), now()),
                )
        triggered = bool(conn.execute("SELECT 1 FROM alerts").fetchone())
        if triggered:
            conn.execute("UPDATE settings SET value=1 WHERE key='degraded'")
    return jsonify(
        message="Synthetic evaluation completed; AI recommendations disabled pending admin review",
        simulated=True,
        degraded=degraded(),
        evaluation_periods=len(demo),
    )


@app.post("/api/demo/recover")
def recover_demo():
    """Classroom simulation only. Production recovery requires auth and passing evaluation."""
    set_degraded(False)
    with db() as conn:
        conn.execute("UPDATE alerts SET acknowledged=1")
    return jsonify(degraded=False, message="DEMO ONLY: admin recovery simulated")


@app.get("/api/dashboard")
def dashboard():
    with db() as conn:
        evaluations = [dict(r) for r in conn.execute("SELECT * FROM evaluations ORDER BY id")]
        alerts = [dict(r) for r in conn.execute("SELECT * FROM alerts ORDER BY id DESC")]
        counts = {
            r["status"]: r["n"]
            for r in conn.execute("SELECT status,COUNT(*) n FROM tickets GROUP BY status")
        }
        waiting = conn.execute(
            "SELECT COUNT(*) FROM review_queue WHERE status='waiting'"
        ).fetchone()[0]
    return jsonify(
        degraded=degraded(),
        ticket_counts=counts,
        review_queue_waiting=waiting,
        evaluations=evaluations,
        alerts=alerts,
        evaluation_type="synthetic class demo, not measured model quality",
    )


@app.get("/health")
def health():
    return jsonify(status="ok", ai_recommendations_enabled=not degraded())


if __name__ == "__main__":
    init_db()
    for token, name in TOKENS.items():
        print(name, token)
    app.run(debug=False, host="127.0.0.1", port=5000)
