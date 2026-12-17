# Unit 10 submission checklist

- [x] README lists which of the five EU laws apply and why.
- [x] Exactly three Part 4 governance patterns are implemented:
  1. Decision audit log
  2. Human review queue
  3. Data export API
- [x] Tests prove each of the three rules.
- [x] GitHub Actions runs the compliance tests on every push and pull request.
- [x] README maps each implemented component to the relevant law(s) and file path.
- [x] Existing Unit 9 safe degradation and monitoring remain working in the project.

## Files to show the lecturer

- `README.md` — scope and law/component map
- `app.py` — the three implemented patterns
- `test_app.py` — governance tests
- `.github/workflows/ci.yml` — automated CI check
