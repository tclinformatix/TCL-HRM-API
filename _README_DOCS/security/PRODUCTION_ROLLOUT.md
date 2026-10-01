# Production rollout: auth and security hardening

A checklist for taking the `security-hardening` branches of HRM, ERP and the
frontend to production. Do the steps in order; each phase says how to confirm it
worked before moving on. Background and the full list of rotated secrets:
`SECRETS_ROTATION_RUNBOOK.md`; server hardening: `HOSTING_SECURITY.md`.

`<hrm-api>`, `<erp-api>` and `<frontend>` stand for the production host names.
App folders on the servers (from the deploy workflows): `root/app/nexora/backend/hrm-api.tclinformatix`,
`root/app/nexora/backend/erp-api.tclinformatix`, `root/app/nexora/frontend/hrm.tclinformatix`.

**What users notice:** everyone is signed out once and signs in again; anyone
still on the default password must choose a new one at that sign-in.

## Phase 0 — Before you merge anything (no downtime)

1. **HTTPS on all three hosts.** `curl -I https://<frontend>` (and both APIs)
   must answer. The refresh token is now a `Secure` cookie: over plain HTTP the
   browser drops it and every session ends after 30 minutes. If a host is still
   HTTP, set up TLS first (e.g. certbot with nginx).
2. **Back up both production databases** (`pg_dump -Fc`), to encrypted storage,
   not OneDrive.
3. **Generate new keys** on your own machine, one per line, and keep them only
   in the server `.env` files:
   `python -c "import secrets; print(secrets.token_urlsafe(64))"`
4. **HRM server `.env`** (`/root/hrm-api.tclinformatix/.env`):

   | Variable | Value |
   |---|---|
   | `PROJECT_ENVIRONMENT` | `production` (check it is there) |
   | `SECRET_KEY` | new key |
   | `JWT_SIGNING_KEY` | another new key |
   | `PROD_ALLOWED_HOSTS` | `<hrm-api>` |
   | `PROD_CORS_ALLOWED_ORIGINS` | `https://<frontend>` |
   | `PROD_CSRF_TRUSTED_ORIGINS` | `https://<frontend>` |
   | `TRUSTED_PROXY_COUNT` | `1` (nginx in front) |
   | `AUTH_REFRESH_COOKIE_SAMESITE` | `Lax` if the frontend and API share a registrable domain (e.g. `hrm.example.com` / `hrm-api.example.com`), otherwise `None` |

   Leave `SERVICE_AUTH_ACCEPT_LEGACY`, `AUTH_RETURN_REFRESH_IN_BODY` and
   `AUTH_ACCEPT_REFRESH_IN_BODY` unset for now (they default to on, which lets
   the old and new versions talk to each other during the rollout).
5. **ERP server `.env`** (`/root/erp-api.tclinformatix/.env`):

   | Variable | Value |
   |---|---|
   | `PROJECT_ENVIRONMENT` | `production` |
   | `SECRET_KEY` | new key (not HRM's) |
   | `PROD_ALLOWED_HOSTS` | `<erp-api>` (was `*`) |
   | `PROD_CORS_ALLOWED_ORIGINS` | `https://<frontend>` |
   | `PROD_CSRF_TRUSTED_ORIGINS` | `https://<frontend>` |
   | `AUTH_CACHE_TTL` | `60` |

6. **Check both `.env` files load** with the production settings, before the
   deploy does it for you. In each app folder:
   `source venv/bin/activate && python3 manage.py check`
   It must say “System check identified no issues”. The old code is still
   running; the new keys only take effect at the restart in Phase 1.
7. **Let `production` accept the merges:** if branch protection blocks them,
   note the rules so you can restore them later.

## Phase 1 — Deploy, in this order

Every push to `production` deploys automatically. The deploy now stops *before*
restarting anything if a step fails (`manage.py check`, `migrate`), so a bad
`.env` leaves the old version running.

1. **Commit and push** the `security-hardening` branch in each repository, and
   open a pull request into `production`. The new "Secret scan" check runs on it.
2. **HRM first.** Merge the HRM pull request. Watch the Actions run to the end.
   It applies migration `authentication.0003_session_security_fields`.
   Confirm:
   - `curl -s -o /dev/null -w '%{http_code}\n' -X POST https://<hrm-api>/api/service_permission/permission-check/check-permission/`
     returns `401` or `403`. Before, this answered without any credentials.
   - `curl -s https://<hrm-api>/no-such-page/ | head -5` shows no Django debug
     page (no "URLconf" / "Page not found (404)" listing). If it does, the server
     runs with development settings: fix `PROJECT_ENVIRONMENT`.
3. **ERP next**, straight after. Merge, watch the run, then confirm:
   - `curl -s -o /dev/null -w '%{http_code}\n' -X POST https://<erp-api>/api/sync_consumer/webhook/`
     returns `401` or `403`.
4. **Frontend last**, straight after. HRM's password-reset emails already link
   to the new reset page, so don't leave a gap here. Merge, watch the run, then
   in a private browser window:
   - Sign in with a normal account. DevTools → Application → Local Storage: no
     `access`/`refresh` tokens. Cookies for `<hrm-api>`: `hrm_refresh` is
     `HttpOnly` and `Secure`.
   - DevTools → Network → the page document: `Content-Security-Policy`,
     `X-Frame-Options: DENY` and `Referrer-Policy` headers are present.
   - Open a few HRM and ERP pages; nothing asks you to sign in again.
   - Sign out, sign in as another user: the menu shows that user's permissions.

### If a deploy goes wrong

- The deploy stopped with a red run: nothing was restarted. Fix the cause
  (usually `.env`) and re-run the workflow.
- The new version runs but misbehaves (HRM): on the server,
  `python3 manage.py migrate authentication 0002` **first** (the old code can't
  write verification codes while the new columns exist), then
  `git reset --hard <previous commit>` and restart the services. ERP and the
  frontend have no migrations: `git reset --hard <previous commit>` and restart.

## Phase 2 — Right after the deploy (HRM server)

```bash
cd /root/hrm-api.tclinformatix && source venv/bin/activate
python3 manage.py revoke_sessions --all              # dry run: count
python3 manage.py revoke_sessions --all --apply      # ends every old login
python3 manage.py flag_default_passwords             # report: who is on the default password
python3 manage.py flag_default_passwords --apply     # they must pick a new one at next sign-in
```

Confirm: sign in with an account that was on the default password; you are
taken to "change password" before anything else.

## Phase 3 — Rotate the remaining secrets (quiet window)

Details per secret: runbook step 3. In short:

1. `SERVICE_AUTH_SECRET`: the same new value in both `.env` files, then restart
   HRM and ERP back to back (`systemctl restart …` and the Celery workers).
   Confirm an ERP page that reads HRM data (e.g. employees in a dropdown) loads.
2. Database passwords: `ALTER ROLE … PASSWORD …` for production, update
   PgBouncer and both `.env` files, restart. Give dev/test/true_test their own
   passwords; today all four environments share one.
3. Redis password, Fixer API key, Firebase service-account key, SMTP passwords.
4. The `admin` password and the test employee's password.

## Phase 4 — A few days later, once nothing has broken

1. HRM and ERP `.env`: `SERVICE_AUTH_ACCEPT_LEGACY=false` (only signed,
   replay-proof service calls from now on). Restart both.
2. HRM `.env`: `AUTH_RETURN_REFRESH_IN_BODY=false` and
   `AUTH_ACCEPT_REFRESH_IN_BODY=false` (refresh token only in the cookie). Restart.
3. Both `.env`: `SECURE_HSTS_SECONDS=31536000`, once you are sure every host
   stays on HTTPS. Restart.
4. Frontend: when the browser console shows no `Content-Security-Policy-Report-Only`
   violations during normal use, move the report-only policy in
   `next.config.mjs` to the enforced header.

## Phase 5 — GitHub

1. **Clean the history:** runbook step 4. This rewrites every commit id, so do it
   only after Phase 1 is merged. Disable the deploy workflows during the
   force-push, and reset the servers afterwards (both described there).
2. **Turn on secret scanning and push protection:** runbook step 5.
3. **Make the "Secret scan" check required** for `production` and `master`
   (Settings → Branches → the rule → "Require status checks to pass" → `gitleaks`),
   and restore any branch-protection rules you relaxed.

## Phase 6 — Server hardening

Work through `HOSTING_SECURITY.md`. In order of risk: Postgres and Redis not
reachable from the internet; firewall allowing only 22/80/443; nginx rate limit
on `/api/auth/`; `/admin/` limited to the office/VPN; employee documents served
only to signed-in users; services running as non-root users.
