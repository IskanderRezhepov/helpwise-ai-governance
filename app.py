"""HelpWise AI: educational prototype for SISE Unit 10 governance homework.

NOT a production IT-support system. The model recommends only approved articles;
uncertain or failed cases go to a human review queue.
"""
import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from flask import Flask, jsonify, render_template_string, request

ROOT = Path(__file__).parent
DATABASE = Path(os.environ.get("HELPWISE_DB", str(ROOT / "helpwise.db")))
MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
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
    conn.row_factory = sqlite3.Row
    return conn


def now():
    return datetime.now(timezone.utc).isoformat()


def subject_hash(user_id: str) -> str:
    """Pseudonymous subject key for audit entries; do not store raw user_id there."""
    return hashlib.sha256(("helpwise-demo-salt:" + user_id).encode("utf-8")).hexdigest()[:24]


def init_db():
    with db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS articles (
                id INTEGER PRIMARY KEY, category TEXT NOT NULL, title TEXT NOT NULL,
                content TEXT NOT NULL, approved INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS tickets (
                id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL DEFAULT 'demo-user',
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

            -- Governance pattern 1: append-only decision audit log.
            CREATE TABLE IF NOT EXISTS decision_audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticket_id INTEGER,
                subject_hash TEXT NOT NULL,
                event_type TEXT NOT NULL,
                model_version TEXT,
                output TEXT NOT NULL,
                confidence REAL,
                factors TEXT,
                reviewer TEXT,
                reason TEXT,
                created_at TEXT NOT NULL);

            -- Governance pattern 2: human review queue.
            CREATE TABLE IF NOT EXISTS review_queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticket_id INTEGER NOT NULL,
                user_id TEXT NOT NULL,
                reason TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'waiting',
                reviewer TEXT,
                reviewer_decision TEXT,
                reviewer_reason TEXT,
                created_at TEXT NOT NULL,
                reviewed_at TEXT);

            INSERT OR IGNORE INTO settings VALUES ('degraded', '0');
            """
        )
        # Migration for an older Unit 9 database that lacked user_id.
        cols = {r[1] for r in conn.execute("PRAGMA table_info(tickets)").fetchall()}
        if "user_id" not in cols:
            conn.execute("ALTER TABLE tickets ADD COLUMN user_id TEXT NOT NULL DEFAULT 'demo-user'")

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

        _model = SentenceTransformer(MODEL_NAME)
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


def audit_decision(conn, *, ticket_id, user_id, event_type, output, confidence=None,
                   factors=None, reviewer=None, reason=None, model_version=MODEL_NAME):
    """Append-only audit entry. The app exposes no update/delete endpoint for this table."""
    conn.execute(
        """INSERT INTO decision_audit_log
           (ticket_id,subject_hash,event_type,model_version,output,confidence,factors,reviewer,reason,created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            ticket_id,
            subject_hash(user_id),
            event_type,
            model_version,
            output,
            confidence,
            json.dumps(factors or {}),
            reviewer,
            reason,
            now(),
        ),
    )


def add_to_review_queue(conn, *, ticket_id, user_id, reason):
    existing = conn.execute(
        "SELECT id FROM review_queue WHERE ticket_id=? AND status='waiting'", (ticket_id,)
    ).fetchone()
    if existing:
        return existing["id"]
    cur = conn.execute(
        "INSERT INTO review_queue(ticket_id,user_id,reason,created_at) VALUES (?,?,?,?)",
        (ticket_id, user_id, reason, now()),
    )
    return cur.lastrowid


@app.get("/")
def home():
    return render_template_string(
        r'''<!DOCTYPE html><html lang="en"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>HelpWise AI Governance Demo</title>
    <style>body{font-family:system-ui;max-width:1050px;margin:35px auto;padding:15px;color:#16283a}
    h1{color:#1d507b}textarea,input{padding:10px;box-sizing:border-box}textarea{width:100%;height:85px}
    button{background:#175f99;color:white;border:0;padding:11px 15px;border-radius:6px;cursor:pointer;margin:6px 5px 6px 0}
    pre{white-space:pre-wrap;background:#f1f5f9;padding:16px;border-radius:7px}
    .panel{border:1px solid #cbd5e1;border-radius:8px;padding:18px;margin:18px 0}.charts{display:grid;grid-template-columns:1fr 1fr;gap:14px}
    .chartbox{border:1px solid #d7dee7;border-radius:7px;padding:10px}.chartbox h3{margin:0 0 8px;font-size:15px}canvas{width:100%;height:190px}
    .alert{padding:10px;border-radius:6px;background:#fff3cd;margin:8px 0}.ok{background:#e7f6ec}</style>
    <h1>HelpWise AI · Unit 10 Governance Demo</h1>
    <p>Educational prototype: approved-article retrieval plus an audit log, human review queue, GDPR rights workflow, monitoring alarms, and safe degradation.</p>
    <section class="panel"><h2>1. Submit IT incident</h2><p>User ID <input id="userId" value="student-001"></p>
    <textarea id="issue">My university VPN disconnects every five minutes.</textarea>
    <p><button onclick="ticket()">Submit ticket</button></p><pre id="ticketOut">Submit a ticket to see a recommendation.</pre></section>
    <section class="panel"><h2>2. Human/user double-check</h2><p>Ticket ID <input type="number" id="ticketId" min="1" value="1"></p>
    <button onclick="feedback('helpful')">Solution worked</button><button onclick="feedback('failed')">Solution failed → human queue</button>
    <button onclick="queue()">View review queue</button><pre id="feedbackOut">Feedback confirms the suggestion or escalates the ticket.</pre></section>
    <section class="panel"><h2>3. Data export API</h2><p>User ID <input id="rightsUser" value="student-001"></p>
    <button onclick="exportData()">Export my data</button><pre id="rightsOut"></pre></section>
    <section class="panel"><h2>4. Monitoring dashboard</h2>
    <button onclick="dashboard()">Refresh dashboard</button><button onclick="simulate()">Run synthetic drift scenario</button>
    <button onclick="recover()">Admin: acknowledge and recover (demo)</button>
    <div id="status"></div><div id="alerts"></div>
    <div class="charts">
      <div class="chartbox"><h3>Accuracy — alarm below 75%</h3><canvas id="cAccuracy" width="460" height="190"></canvas></div>
      <div class="chartbox"><h3>Wrong high-confidence — alarm above 10%</h3><canvas id="cWrong" width="460" height="190"></canvas></div>
      <div class="chartbox"><h3>Escalation rate — alarm above 40%</h3><canvas id="cEsc" width="460" height="190"></canvas></div>
      <div class="chartbox"><h3>Feedback coverage — alarm below 60%</h3><canvas id="cFeedback" width="460" height="190"></canvas></div>
    </div><pre id="dashOut"></pre></section>
    <script>
    async function call(path,method='GET',body){let r=await fetch(path,{method,headers:{'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});let d=await r.json();d.http_status=r.status;return d}
    async function ticket(){let d=await call('/api/tickets','POST',{user_id:document.getElementById('userId').value,description:document.getElementById('issue').value});document.getElementById('ticketOut').textContent=JSON.stringify(d,null,2);if(d.ticket_id)document.getElementById('ticketId').value=d.ticket_id}
    async function feedback(value){let id=document.getElementById('ticketId').value;let d=await call('/api/tickets/'+id+'/feedback','POST',{outcome:value});document.getElementById('feedbackOut').textContent=JSON.stringify(d,null,2);dashboard()}
    async function queue(){document.getElementById('feedbackOut').textContent=JSON.stringify(await call('/api/review-queue'),null,2)}
    async function exportData(){let u=document.getElementById('rightsUser').value;document.getElementById('rightsOut').textContent=JSON.stringify(await call('/api/users/'+encodeURIComponent(u)+'/export'),null,2)}
    function drawChart(id,values,threshold,mode){const c=document.getElementById(id),x=c.getContext('2d'),w=c.width,h=c.height,p=34;x.clearRect(0,0,w,h);x.strokeStyle='#94a3b8';x.lineWidth=1;x.beginPath();x.moveTo(p,10);x.lineTo(p,h-p);x.lineTo(w-8,h-p);x.stroke();for(let i=0;i<=4;i++){let y=10+(h-p-10)*i/4;x.fillStyle='#64748b';x.font='11px system-ui';x.fillText(String(Math.round((1-i/4)*100))+'%',2,y+4)}const yy=v=>10+(1-v)*(h-p-10),xx=i=>p+(w-p-12)*(values.length<=1?0:i/(values.length-1));x.setLineDash([6,4]);x.strokeStyle='#b45309';x.beginPath();x.moveTo(p,yy(threshold));x.lineTo(w-8,yy(threshold));x.stroke();x.setLineDash([]);if(!values.length)return;x.strokeStyle='#175f99';x.lineWidth=2;x.beginPath();values.forEach((v,i)=>{i?x.lineTo(xx(i),yy(v)):x.moveTo(xx(i),yy(v))});x.stroke();values.forEach((v,i)=>{x.fillStyle=(mode==='min'?v<threshold:v>threshold)?'#b91c1c':'#175f99';x.beginPath();x.arc(xx(i),yy(v),4,0,Math.PI*2);x.fill();x.fillStyle='#334155';x.fillText(String(i+1),xx(i)-3,h-9)})}
    function renderDashboard(d){document.getElementById('status').innerHTML='<div class="'+(d.degraded?'alert':'alert ok')+'"><b>AI recommendations:</b> '+(d.degraded?'DISABLED — safe human routing active':'enabled')+'</div>';document.getElementById('alerts').innerHTML=(d.alerts||[]).slice(0,8).map(a=>'<div class="alert">Alert: '+a.detail+'</div>').join('');let e=d.evaluations||[];drawChart('cAccuracy',e.map(v=>v.accuracy),.75,'min');drawChart('cWrong',e.map(v=>v.wrong_high_confidence),.10,'max');drawChart('cEsc',e.map(v=>v.escalation),.40,'max');drawChart('cFeedback',e.map(v=>v.feedback_coverage),.60,'min');document.getElementById('dashOut').textContent=JSON.stringify({degraded:d.degraded,ticket_counts:d.ticket_counts,review_queue_waiting:d.review_queue_waiting,evaluation_type:d.evaluation_type},null,2)}
    async function dashboard(){renderDashboard(await call('/api/dashboard'))} async function simulate(){let d=await call('/api/demo/evaluate','POST',{});await dashboard();document.getElementById('dashOut').textContent=JSON.stringify(d,null,2)} async function recover(){let d=await call('/api/demo/recover','POST',{});await dashboard();document.getElementById('dashOut').textContent=JSON.stringify(d,null,2)} dashboard()</script></html>'''
    )


@app.post("/api/tickets")
def create_ticket():
    data = request.get_json(silent=True) or {}
    user_id = str(data.get("user_id", "demo-user")).strip() or "demo-user"
    description = str(data.get("description", "")).strip()
    if len(description) < 15:
        return jsonify(error="Please describe the issue in at least 15 characters."), 400

    article_id, score, status = None, None, "escalated"
    error = None
    queue_reason = None

    if degraded():
        queue_reason = "degraded_mode"
    else:
        try:
            article_id, score = retrieve(description)
            if article_id and score >= SIMILARITY_THRESHOLD:
                status = "solution_suggested"
            else:
                queue_reason = "low_similarity"
        except Exception as exc:
            error = f"AI unavailable ({type(exc).__name__}); ticket escalated safely."
            queue_reason = "model_unavailable"

    with db() as conn:
        cur = conn.execute(
            """INSERT INTO tickets(user_id,description,category,status,article_id,similarity,created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (
                user_id,
                description,
                "IT Support",
                status,
                article_id if status == "solution_suggested" else None,
                score,
                now(),
            ),
        )
        ticket_id = cur.lastrowid
        article = (
            conn.execute("SELECT id,title,content FROM articles WHERE id=?", (article_id,)).fetchone()
            if status == "solution_suggested"
            else None
        )
        if status == "solution_suggested":
            audit_decision(
                conn,
                ticket_id=ticket_id,
                user_id=user_id,
                event_type="ai_recommendation",
                output="solution_suggested",
                confidence=score,
                factors={"article_id": article_id, "threshold": SIMILARITY_THRESHOLD},
            )
        else:
            qid = add_to_review_queue(
                conn, ticket_id=ticket_id, user_id=user_id, reason=queue_reason or "human_review"
            )
            audit_decision(
                conn,
                ticket_id=ticket_id,
                user_id=user_id,
                event_type="routing",
                output="human_review",
                confidence=score,
                factors={"queue_id": qid, "reason": queue_reason},
                reason=error,
            )

    return (
        jsonify(
            ticket_id=ticket_id,
            status=status,
            similarity=score,
            article=dict(article) if article else None,
            notice=error or ("AI degraded; human routing active" if degraded() else None),
        ),
        201,
    )


@app.post("/api/tickets/<int:ticket_id>/feedback")
def post_feedback(ticket_id):
    data = request.get_json(silent=True) or {}
    outcome = data.get("outcome")
    if outcome not in ("helpful", "failed"):
        return jsonify(error="outcome must be 'helpful' or 'failed'"), 400
    with db() as conn:
        ticket = conn.execute("SELECT id,user_id,status FROM tickets WHERE id=?", (ticket_id,)).fetchone()
        if not ticket:
            return jsonify(error="Ticket not found"), 404
        if ticket["status"] != "solution_suggested":
            return jsonify(error="Only tickets with a recommended solution can receive resolution feedback"), 409
        status = "resolved" if outcome == "helpful" else "escalated"
        conn.execute("UPDATE tickets SET feedback=?,status=? WHERE id=?", (outcome, status, ticket_id))
        if outcome == "failed":
            qid = add_to_review_queue(
                conn, ticket_id=ticket_id, user_id=ticket["user_id"], reason="user_reported_failure"
            )
            audit_decision(
                conn,
                ticket_id=ticket_id,
                user_id=ticket["user_id"],
                event_type="feedback",
                output="human_review",
                factors={"queue_id": qid},
                reason="Suggested solution failed",
            )
        else:
            audit_decision(
                conn,
                ticket_id=ticket_id,
                user_id=ticket["user_id"],
                event_type="feedback",
                output="resolved",
                reason="User confirmed solution worked",
            )
    return jsonify(ticket_id=ticket_id, feedback=outcome, status=status)


@app.get("/api/review-queue")
def get_review_queue():
    with db() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM review_queue WHERE status='waiting' ORDER BY id"
            ).fetchall()
        ]
    return jsonify(items=rows, count=len(rows))


@app.post("/api/review-queue/<int:queue_id>/decide")
def decide_review(queue_id):
    data = request.get_json(silent=True) or {}
    decision = str(data.get("decision", "")).strip()
    reviewer = str(data.get("reviewer", "")).strip()
    reason = str(data.get("reason", "")).strip()
    if decision not in ("resolved", "needs_more_info", "escalated"):
        return jsonify(error="decision must be resolved, needs_more_info, or escalated"), 400
    if not reviewer or not reason:
        return jsonify(error="reviewer and reason are required"), 400

    with db() as conn:
        item = conn.execute("SELECT * FROM review_queue WHERE id=?", (queue_id,)).fetchone()
        if not item:
            return jsonify(error="Queue item not found"), 404
        if item["status"] != "waiting":
            return jsonify(error="Queue item already reviewed"), 409
        conn.execute(
            """UPDATE review_queue SET status='reviewed',reviewer=?,reviewer_decision=?,
               reviewer_reason=?,reviewed_at=? WHERE id=?""",
            (reviewer, decision, reason, now(), queue_id),
        )
        conn.execute("UPDATE tickets SET status=? WHERE id=?", (decision, item["ticket_id"]))
        audit_decision(
            conn,
            ticket_id=item["ticket_id"],
            user_id=item["user_id"],
            event_type="human_review",
            output=decision,
            reviewer=reviewer,
            reason=reason,
            model_version=None,
        )
    return jsonify(queue_id=queue_id, status="reviewed", decision=decision, reviewer=reviewer)


@app.get("/api/audit/<int:ticket_id>")
def get_audit(ticket_id):
    with db() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM decision_audit_log WHERE ticket_id=? ORDER BY id", (ticket_id,)
            ).fetchall()
        ]
    return jsonify(ticket_id=ticket_id, entries=rows)


@app.get("/api/users/<user_id>/export")
def export_user_data(user_id):
    """GDPR-style access/portability demo. Production use requires authentication."""
    with db() as conn:
        tickets = [
            dict(r) for r in conn.execute("SELECT * FROM tickets WHERE user_id=? ORDER BY id", (user_id,))
        ]
        reviews = [
            dict(r)
            for r in conn.execute("SELECT * FROM review_queue WHERE user_id=? ORDER BY id", (user_id,))
        ]
        audit = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM decision_audit_log WHERE subject_hash=? ORDER BY id",
                (subject_hash(user_id),),
            )
        ]
    return jsonify(
        user_id=user_id,
        format="JSON",
        tickets=tickets,
        review_history=reviews,
        decision_history=audit,
    )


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
    set_degraded(True)
    return jsonify(
        message="Synthetic evaluation completed; AI recommendations disabled pending admin review",
        simulated=True,
        degraded=True,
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


init_db()
if __name__ == "__main__":
    app.run(debug=False, host="127.0.0.1", port=5000)
