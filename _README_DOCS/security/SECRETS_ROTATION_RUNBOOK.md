# Secrets rotation runbook

Some NEXORA credentials have been exposed (see "Why" below) and must be replaced.
Work through the steps in order; `PRODUCTION_ROLLOUT.md` in this folder says where
each step fits into the deploy. None of them can be undone by the application
itself, so each is for a person with server access to run. **No secret values
appear in this document; never paste them into tickets, chats or commits.**

## Why

Found by scanning every commit on every branch of the three GitHub repositories
(gitleaks with the rules in `.gitleaks.toml`, plus a search for every value in the
local `.env` files).

| Exposure | Where on GitHub | What it gives an attacker |
|---|---|---|
| Production ERP `.env` backup | ERP history, commit `dd7732d9` (`.env.bak.20260811`) | ERP `SECRET_KEY`, production database host and password, the test/true_test database password, `SERVICE_AUTH_SECRET`, `SERVICE_SECRET_*`, `FIXER_API_KEY` |
| Old HRM `SECRET_KEY`s (`django-insecure-…`) | HRM history, `.github/workflows/hrm.yml` (2025) | Forged HRM login tokens, **if** a server still uses one of them |
| Superuser password | HRM `tests/delete-300-employees.spec.ts` (on `production`) | Login as `admin` wherever that password is still set |
| Employee login | ERP `tests/procurement_management/{procurement_api_test,grn_api_test}.py` (on `production`) | Login as that employee; also shows the default-password scheme `{PREFIX}@{prefix}{employee id}` |
| NextAuth secret and demo login | FRONTEND `src/app/api/auth/[...nextauth]/options.js`, `API_FOLDER_README.md` | Nothing any more (NextAuth is removed), but the values are public |
| One database password for every environment | Local `.env` files: dev, test, true_test and prod, HRM and ERP, all use the same password | Anyone with a developer `.env` can reach production data |
| Everything under OneDrive | `.env` files, production database dumps (`ERP Data Backups/…`) | Copies synced to cloud storage |
| Unexpired JWTs in Playwright console logs | `.playwright-mcp/console-*.log` (true_test, local only) | API access as those users |

The code no longer contains any of these values (they come from environment
variables), but every old value stays valid until it is changed. A secret that
has been on GitHub must be treated as known even after the history is cleaned.

## 1. Revoke login tokens

The test environments issued 60-day access tokens; the new code issues 30-minute
ones, but tokens already issued stay valid until revoked. On each HRM server,
after deploying the new code:

```bash
python manage.py revoke_sessions --all            # dry run: shows the count
python manage.py revoke_sessions --all --apply    # every existing login ends
```

Rotating HRM's `JWT_SIGNING_KEY` (step 3) also invalidates every token at once.

## 2. Change passwords that were written in files

- The `admin` superuser, in every environment where it has that password.
- The employee account used by the ERP procurement test scripts.
- Every account still on the default password: `flag_default_passwords` (step 6)
  makes them choose a new one at next login. The scheme is public now, so this
  is not optional.

Test scripts take credentials only from the environment:
`E2E_ADMIN_USERNAME/E2E_ADMIN_PASSWORD`, `NEXORA_TEST_IDENTIFIER/NEXORA_TEST_PASSWORD`,
`E2E_USERNAME/E2E_PASSWORD` (Playwright).

## 3. Rotate the application secrets

Generate every new value with a CSPRNG:
`python -c "import secrets; print(secrets.token_urlsafe(64))"`.
Use **different values per environment** (dev, test, true_test, prod).

| Variable | Service(s) | Notes |
|---|---|---|
| `SECRET_KEY` | ERP, HRM (different values) | Production now **refuses to start** with a `django-insecure-…` key or one shorter than 50 characters; `manage.py check` shows the error. |
| `JWT_SIGNING_KEY` | HRM (new) | Signs login tokens. Falls back to `SECRET_KEY` when unset; set it so either key can be rotated alone. Changing it signs everybody out. |
| `SERVICE_AUTH_SECRET` | ERP **and** HRM (same value) | Deploy to both, then restart both. Calls between them fail between the two restarts, so do it in a quiet window. |
| `SERVICE_SECRET_ERP_TO_HRM`, `SERVICE_SECRET_HRM_TO_ERP` | ERP, HRM | Only the service registry uses them now; rotate anyway (leaked). |
| `PROD_DATABASE_PASSWORD` (+ the other DB passwords) | Postgres, ERP, HRM, PgBouncer | `ALTER ROLE … PASSWORD '…'`, update PgBouncer `userlist.txt`, then both `.env` files. Give dev/test/true_test their own roles and passwords: today all four environments share one. |
| `REDIS_SERVER_PASSWORD` | Redis, ERP, HRM, Celery | `requirepass`/ACL in redis.conf, then the `.env` files; restart Celery workers too. |
| `FIXER_API_KEY` | ERP | Regenerate in the Fixer dashboard. |
| Firebase service account (`PRIVATE_KEY`, `PRIVATE_KEY_ID`, …) | HRM | Create a new key in Google Cloud IAM, delete the old key id. |
| SMTP passwords | HRM database (`utils` SMTP config) | Stored in plaintext and present in the production dumps: change them at the mail provider. |

Check the old HRM keys too: if any server's `.env` has a `SECRET_KEY` that starts
with `django-insecure-`, it is one of the leaked or placeholder keys.

## 4. Remove the secrets from git history

Rotation (step 3) is what protects you; this only stops the values being
downloadable. Do it **after** the security-hardening branches are merged and
deployed, because every commit id changes.

What the rewrite does (rehearsed on copies of all three repositories: every
commit and branch kept, and the rewritten history scans clean):

- ERP: delete `.env.bak.20260811` from every commit.
- All three: replace each leaked value (the list in "Why") with `***REMOVED***`
  in every file of every commit on every branch (`git filter-repo --replace-text`).
- Scan the result with `gitleaks` before anything is pushed.

Things that break a naive attempt:

- `git push --mirror` fails on GitHub (pull-request refs are read-only): push
  branches and tags only (`refs/heads/*`, `refs/tags/*`).
- On Windows, one old HRM commit has a file name that is not a valid Windows
  path; set `core.protectNTFS false` in the temporary mirror clone.
- `git filter-repo` removes the `origin` remote on purpose; add it back to push.
- Pushing to `production` triggers the deploy workflows, and their `git pull`
  cannot follow rewritten history. **Disable the "Deploy to Production"
  workflows** (Actions → workflow → ⋯ → Disable) before the force-push. Then on
  each server run `git fetch origin && git reset --hard origin/production` in the
  app folder (`.env`, `venv`, media and logs are untracked and stay), and enable
  the workflows again.
- Branch protection on `production`/`master` blocks force-pushes: allow them for
  the duration, then restore.

Afterwards:

- Every clone still holds the old commits, and pushing any old branch would put
  the secrets back. On every machine, commit or stash work, then run
  `resync-local-clones.sh` (in the cleanup kit, outside the repos). It only
  moves branches; untracked and ignored files are not touched. Local branches
  that are not on GitHub are listed, not deleted; don't push them.
- GitHub keeps old commits reachable through pull-request refs and caches. Open
  a request at https://support.github.com (“Remove sensitive data”) for each
  repository and list the old commit ids (`dd7732d9` and the commits that touched
  the files above).
- Delete the cleanup kit folder; its replacement lists contain the leaked values.

## 5. Stop it happening again

In each repository on GitHub (needs admin; free for public repositories, needs
GitHub Secret Protection for private organisation repositories):

1. **Settings → Security → Advanced Security** (older UI: "Code security and analysis").
2. **Secret Protection / Secret scanning → Enable.** GitHub then scans the whole
   history and lists what it finds under **Security → Secret scanning**.
3. **Push protection → Enable.** A push that contains a recognised token is
   refused, with a link to allow it only if it is a false positive.
4. **Dependabot alerts** and **Dependabot security updates → Enable.**
5. For all repositories at once: organisation **Settings → Advanced Security →
   Configurations**, apply a configuration with the above to every repository.

GitHub's scanners only know provider token formats (AWS, Google, Stripe, …).
They would **not** have caught any of the leaks above (passwords, Django keys,
a `.env` file), so the repositories also carry their own scan:

- `.github/workflows/secret-scan.yml` runs `gitleaks` with `.gitleaks.toml` on
  every push and pull request and fails the run on a finding. To make it
  blocking, add it as a required status check in the branch protection rule for
  `production` and `master` (Settings → Branches).
- `.pre-commit-config.yaml` runs the same scan before each local commit. Once per
  clone: `pip install pre-commit` then `pre-commit install`.
- A real false positive goes in the `[allowlist]` of `.gitleaks.toml`, or gets a
  `gitleaks:allow` comment on that line.

## 6. After rotating

- `python manage.py flag_default_passwords` (HRM, report), then `--apply`: every
  account still on the default password must set a new one at next login.
- Once HRM **and** ERP run the new code everywhere: set
  `SERVICE_AUTH_ACCEPT_LEGACY=false` on both (refuses the old, replayable signature).
- Once the new frontend is deployed: set `AUTH_RETURN_REFRESH_IN_BODY=false` and
  `AUTH_ACCEPT_REFRESH_IN_BODY=false` on HRM (refresh token only in the HttpOnly cookie).

## 7. Move data off OneDrive

- `ERP Data Backups/` (production `.dump` / `.bak` files, plaintext SMTP passwords,
  password hashes): move to encrypted storage (an encrypted volume, or a bucket
  with server-side encryption and restricted access), then delete from OneDrive
  **and** its recycle bin / version history.
- Keep `.env` files outside synced folders, or exclude them from OneDrive sync.
