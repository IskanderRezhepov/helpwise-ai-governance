# HelpWise AI — Unit 10 AI Governance Homework

**Educational prototype only. Not a production IT-support system.**

HelpWise accepts a university IT-support ticket, matches it to an **approved** help article using a sentence-transformer embedding model, and either suggests that article or routes the case to a human. Unit 10 adds governance controls around the model rather than trying to make the model itself more accurate.

## 1. Scope: which EU laws apply?

| Law | Applies to HelpWise? | Why |
|---|---|---|
| **GDPR** | **Yes** | Tickets and user IDs are personal data. Users need access/erasure rights, minimisation and accountable processing. |
| **EU AI Act** | **Yes, but this use case is not treated as high-risk** | HelpWise uses an AI model to recommend support content and must be transparent about AI use. Human review is also used as a safety control. |
| **Cyber Resilience Act (CRA)** | **Mostly no for this prototype** | The lecture notes say pure SaaS is mostly outside CRA scope. If HelpWise were shipped as connected product software, CRA duties would need reassessment. |
| **Data Act** | **Not materially for this prototype** | HelpWise is not a connected product generating IoT/device data and is not being designed here as a cloud-switching service. |
| **Product Liability Directive (PLD)** | **Potentially yes if commercially supplied** | Software/AI placed on the market can create liability if defective and harmful. Reproducible decision evidence is therefore useful even in this low-impact prototype. |

This scope is based on the Unit 10 lecture framing and is a coursework analysis, not legal advice.

## 2. Three governance patterns implemented

Exactly three Part 4 patterns are implemented.

### Pattern A — Decision audit log

**Files:** `app.py` (`decision_audit_log`, `audit_decision`, `/api/audit/<ticket_id>`)

Every AI recommendation, human-routing event, user failure feedback, and human review decision creates a trace. The log stores:

- ticket ID;
- a pseudonymous subject hash instead of the raw user ID;
- event type;
- model version;
- output;
- similarity/confidence value when available;
- reason/factors;
- human reviewer and reason when a human decides;
- timestamp.

**Law mapping:** GDPR accountability / automated-decision transparency; AI Act record-keeping pattern; PLD evidence/reproducibility.

### Pattern B — Human review queue

**Files:** `app.py` (`review_queue`, `add_to_review_queue`, `/api/review-queue`, `/api/review-queue/<id>/decide`)

A case is sent to a human when:

- similarity is below the illustrative threshold;
- the AI component is unavailable;
- monitoring has put the app into degraded mode;
- a user says the suggested solution failed.

A reviewer must submit both a decision and a written reason. That review is added to the audit log.

**Law mapping:** AI Act human-oversight architecture pattern; GDPR Art. 22-style human intervention/contestability principle where automated decisions could matter. In HelpWise this is also an internal safety measure because the support recommender is not classified here as high-risk.

### Pattern C — Data export API

**Files:** `app.py` (`/api/users/<user_id>/export`)

The prototype provides a self-service JSON export containing the user's tickets, review history and decision history in one machine-readable package.

**Law mapping:** GDPR access and portability architecture pattern (Arts. 15 and 20). Production use would require strong identity verification and authorization before the export is released.

## 3. Tests proving the rules

Run:

```bash
pip install -r requirements-test.txt
pytest -q
```

The test suite checks the governance rules, not just whether the app starts. For a lightweight test-only environment, install `requirements-test.txt`:

1. `test_decision_audit_log_records_ai_recommendation` — a model recommendation creates an audit record with model/output/confidence and a pseudonymous subject key.
2. `test_human_review_queue_receives_uncertain_case` — a low-similarity case enters the human queue; the reviewer must provide a named reviewer, decision and reason.
3. `test_data_export_returns_all_user_operational_data` — the JSON export contains the user's ticket and decision history.
4. `test_degraded_mode_routes_to_human` — when AI is disabled, even a potentially strong match is routed to a person.
5. Existing monitoring alarm and input-validation rules are also tested.

Tests monkeypatch model retrieval, so the governance tests do **not** need to download the sentence-transformer model.

## 4. CI: automated compliance check

**File:** `.github/workflows/ci.yml`

GitHub Actions runs on **every push and pull request** and executes:

```bash
pytest -q
```

A governance regression therefore fails CI before code is merged.

## 5. Component-to-law map

| Component / pattern | Main law(s) | Lecture mapping | File path |
|---|---|---|---|
| Decision audit log | GDPR, AI Act, PLD | Decision audit log; evidence and accountability | `app.py` |
| Human review queue | AI Act, GDPR | Human review queue / human intervention | `app.py` |
| Data export API | GDPR | Access / portability in machine-readable format | `app.py` |
| Automated compliance tests | Supports all three patterns | “Test that each actually works” | `test_app.py` |
| CI compliance gate | Governance process | “Automate one check in CI” | `.github/workflows/ci.yml` |

## Install and run

Python 3.10+ recommended.

```bash
python -m venv .venv
# Windows PowerShell
.venv\Scripts\Activate.ps1
# macOS/Linux
# source .venv/bin/activate

pip install -r requirements.txt
python app.py
```

Open <http://127.0.0.1:5000>.

The first real AI request may download `sentence-transformers/all-MiniLM-L6-v2`. If the model cannot load, HelpWise safely routes the ticket to the human queue.

## Useful API calls

```text
POST   /api/tickets
POST   /api/tickets/<ticket_id>/feedback
GET    /api/review-queue
POST   /api/review-queue/<queue_id>/decide
GET    /api/audit/<ticket_id>
GET    /api/users/<user_id>/export
GET    /api/dashboard
POST   /api/demo/evaluate
POST   /api/demo/recover
GET    /health
```

## Monitoring and graceful degradation retained from Unit 9

The dashboard still demonstrates four synthetic monitoring measures with alarm lines:

- accuracy below 75%;
- wrong high-confidence rate above 10%;
- escalation rate above 40%;
- feedback coverage below 60%.

The values are made-up classroom data, **not measured model quality**. The synthetic incident switches the system to degraded mode so new tickets go to humans until recovery is acknowledged.

## Important prototype limitations

- No login or identity verification is implemented. The export endpoint is therefore demonstration-only.
- `user_id` is supplied by the caller and must not be trusted in production.
- The deterministic subject hash is pseudonymisation, not anonymisation.
- The 0.70 similarity cutoff is illustrative and not a calibrated 70% probability.
- The CI workflow tests software rules but is not a legal compliance certification.
- The project is coursework and not legal advice.
