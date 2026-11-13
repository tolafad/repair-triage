# Build guide, Day 4: the web app (Flask)

> **Build log, kept as written on 10 Nov.** It records how this part was built at the time, including steps later changed (for example the class account, before the build moved to the personal account on 8 Nov, D9). The current setup, run and deploy instructions are in the README; counts here (tests, cases) are as of that day.

A staff tool for repairs officers: new report -> case page -> review queue -> decision. Not a chat screen.

## Files
| File | What it does |
|---|---|
| `app/web.py` | Flask routes: `/login`, `/` (new report), `POST /cases`, `/cases/<id>`, `/cases/<id>/photos/<n>`, `/queue`, `POST /cases/<id>/decision`, `/health` |
| `app/store.py` | `LocalStore`: SQLite + photo folder under `runs/web` (git-ignored). The reviewer decision is a conditional write (R3). `DynamoStore` comes with the AWS deploy (Day 5) |
| `app/templates/*.html`, `app/static/style.css` | Pages. No CDN, no external fonts or scripts |
| `tests/unit/test_web.py` | 15 tests: sign-in, CSRF, submit, rejected/not-a-repair, HTML escaping, queue order, R1, R2, R3, manual triage, photo path |

## Design choices
- **What the officer acts on comes from the rules**, not the model: the priority, deadlines and review reasons are rendered from the decision; the AI summary sits in its own box labelled "AI, checked", with each source's passage one click away.
- **Rejected and not-a-repair reports are not stored**: the form comes back with the message and what was typed.
- **manual_triage cases** (AI unavailable) are stored and go to the top of the queue; they can only be overridden, since there is no AI assessment to approve.
- **Override keeps the original**: the rules' priority and the AI summary stay on the page beside the officer's decision.
- **Security basics**: password sign-in with the officer's name recorded on decisions; CSRF token on every form; session cookie HttpOnly + SameSite=Lax; Jinja escapes all text; photos served only through the app with the type checked from the file's bytes; no path traversal out of the photo folder. Not built (stated as limitations): per-user accounts (Cognito), HTTPS (ALB + ACM).
- **Synchronous triage** (10 to 30 s per report) with a "Working..." message. A queue/worker would be the production design; stated as a limitation.

## Run it locally
```powershell
cd "<PROJECT_DIR>"
$env:AWS_PROFILE = "personal"
$env:APP_PASSWORD = "pick-a-demo-password"
uv run pytest -q                       # expect 173 passed
uv run flask --app "app.web:create_default_app()" run
```
Open http://127.0.0.1:5000, sign in with any name and that password.

## Manual checks (record results in the test plan)
1. **N2** with `tests\photos\mould-bedroom.png` (RH-10482): P2, investigate-by date, sources expand.
2. **E2** with `cat.png`: "Photo does not show the problem described" in the review box.
3. **E7** with `not-an-image.jpg`: form returns with the message, nothing in the queue.
4. **R1**: approve N2 -> "Approved by <name> at <time>", case leaves the queue.
5. **R2**: override a case to P4 without a reason -> refused; with a reason -> saved, original still shown.
6. **R3**: open the same open case in two tabs, approve in one, then decide in the other -> "already decided", first decision stands.
7. Queue order: a P1 (N4, `wiring-exposed.png`) above a P2.
