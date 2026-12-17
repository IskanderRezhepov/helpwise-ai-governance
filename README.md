# HelpWise AI · SISE Unit 10

HelpWise matches university IT tickets to approved articles with the sentence-transformer `all-MiniLM-L6-v2`. Cosine similarity below 0.70, unavailable AI and degraded mode all route to human support without showing a recommendation.

## Install and run

Use Python 3.12 in a virtual environment.

```sh
python -m pip install -r requirements.txt
python -m pytest -q
python app.py
```

Open http://127.0.0.1:5000. Paste the console token for `student-001` or `student-002` into the demo token field. Submit a fictional issue of at least 15 characters. First use downloads the model. Switch to the `reviewer` token for the queue, decisions and monitoring controls. Tokens change on restart. The app creates `helpwise10.db` locally.

## EU laws and scope

The [GDPR](https://eur-lex.europa.eu/eli/reg/2016/679/oj/eng/) applies when tickets identify people. Access covers personal data. Portability has narrower conditions, including automated processing based on consent or contract and data supplied by the person.

The [EU AI Act](https://eur-lex.europa.eu/eli/reg/2024/1689/oj/eng) informs the AI notice shown before submission. Routine IT suggestions do not determine admission, grades or educational access. We treat this use as outside the high-risk education category and use Articles 12 and 14 as voluntary design guidance.

## Three governance patterns

1. **Decision Audit Log** — SQLite triggers block edits and deletion. A SHA-256 chain links decisions. Each records time, decision ID, keyed user, ticket and input hashes, model revision, output, similarity when available, reason, review status, reviewer when applicable and retention date. Reviewers can check `chain_valid` at `GET /api/audit/<ticket_id>`.
2. **Human Review Queue** — Fallbacks, failed or contested suggestions and a random 5% of confident matches enter the queue. A reviewer must supply a decision and written reason. Confirmation preserves the current outcome. Override escalates. Both append audit events.
3. **Data Export API** — `GET /api/users/<user_id>/export` requires `Authorization: Bearer <token>`. The token owner receives JSON tickets, feedback, reviews and linked decision history. A different user's ID returns 403.

| Component | Law | Relevant article / duty | Code file | Test file |
|---|---|---|---|---|
| Decision Audit Log | GDPR, AI Act | Art. 5(1)(c), 5(2) minimisation and accountability, AI Act Art. 12 logging guidance | audit.py | test_app.py |
| Human Review Queue | AI Act | Art. 14 human oversight guidance | review.py, app.py | test_app.py |
| Data Export API | GDPR | Arts. 15, 20, 32 access, conditional portability and security | export.py, app.py | test_app.py |
| AI notice | AI Act | Art. 50(1) direct interaction transparency | templates/index.html | test_app.py |

## CI

`.github/workflows/tests.yml` runs pytest on every push and pull request. Any failure fails the job. Tests use temporary databases and simulated model outputs. The smoke test loads the home page and health endpoint.

## Known limitations

- Local demo credentials share one console. Use fictional data and omit personal details from review reasons. Retention dates flag review after 90 days. Deletion is manual. A database administrator could rewrite the chain or truncate its end.
- Monitoring uses synthetic cycles. Accuracy below 75%, wrong high-confidence rate above 10%, escalation above 40% or feedback coverage below 60% triggers degraded mode until reviewer recovery. Model quality and the similarity threshold need real validation.

## Submission checklist

- [ ] Run pytest and try a real model recommendation.
- [ ] Demonstrate escalation, review, audit verification and a blocked cross-user export.
- [ ] Push the source and workflow without local databases or tokens. Confirm a green Actions run.
