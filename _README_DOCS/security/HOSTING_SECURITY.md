# Hosting security and rollout

What the servers around HRM, ERP and the frontend need, and the order to deploy
the auth hardening in. The application now refuses unsigned service calls,
enforces per-login sessions, rate-limits authentication and sends security
headers; the items below are what only the hosting layer can do.

## Rollout order (no downtime)

HRM (with its migration), then ERP, then the frontend, then the post-deploy
commands and, days later, the transition flags. The step-by-step checklist,
with the checks after each step and the rollback, is `PRODUCTION_ROLLOUT.md`.

### Settings to set per environment

| Variable | Service | Value |
|---|---|---|
| `SECRET_KEY` | ERP, HRM | Long random value, different per service and environment. Production refuses to start with a `django-insecure-…` or short key. |
| `JWT_SIGNING_KEY` | HRM | Long random value; signs login tokens (falls back to `SECRET_KEY`). |
| `PROD_ALLOWED_HOSTS` | ERP | API host names (was `*`) |
| `PROD_CORS_ALLOWED_ORIGINS` | ERP, HRM | Frontend origin(s), e.g. `https://erp.example.com`. Credentialed CORS is allow-all until this is set. |
| `PROD_CSRF_TRUSTED_ORIGINS` | ERP, HRM | Same origins |
| `AUTH_REFRESH_COOKIE_SECURE` | HRM | `true` (default in prod). Must be `false` only on a plain-HTTP host, where a Secure cookie is never stored. |
| `AUTH_REFRESH_COOKIE_SAMESITE` | HRM | `Lax` when frontend and API share a site (same registrable domain); `None` (+ Secure) if they are on different sites. |
| `AUTH_REFRESH_COOKIE_DOMAIN` | HRM | Usually unset |
| `TRUSTED_PROXY_COUNT` | HRM | Number of proxies appending to `X-Forwarded-For` (1 behind nginx, 0 without). Rate limits key on the real client IP. |
| `SECURE_HSTS_SECONDS` | ERP, HRM | `31536000` once every host is on HTTPS |
| `AUTH_CACHE_TTL` | ERP | ≤ 60 |

**The HttpOnly refresh cookie needs HTTPS in production.** Without it, sessions
end when the 30-minute access token expires.

## Network

- **Postgres and Redis must not be on public IPs.** Bind to `127.0.0.1` or a
  private network; firewall 5432/6432/6379 from everywhere else. Redis uses
  pickle serialization, so write access to Redis is code execution on the app servers.
- Redis: `requirepass` / ACL users per app, `rename-command FLUSHALL ""`, `protected-mode yes`.
- Postgres: `pg_hba.conf` limited to the app hosts, `scram-sha-256`, separate
  roles for dev/test/prod; PgBouncer `auth_type = scram-sha-256`.
- Host firewall (ufw/nftables): allow only 22 (from admin IPs), 80, 443.
- SSH: keys only, `PermitRootLogin no`, fail2ban on sshd.

## nginx (in front of both APIs and Next.js)

```nginx
server_tokens off;
client_max_body_size 25m;

# TLS
ssl_protocols TLSv1.2 TLSv1.3;
add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;

# Real client IP for the apps (TRUSTED_PROXY_COUNT=1)
proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
proxy_set_header X-Forwarded-Proto $scheme;

# Brute-force brake in front of the app's own limits
limit_req_zone $binary_remote_addr zone=auth:10m rate=30r/m;
location /api/auth/ {
    limit_req zone=auth burst=20 nodelay;
    proxy_pass http://hrm_upstream;
}

# Django admin only from the office / VPN
location /admin/ {
    allow 203.0.113.0/24;   # replace
    deny all;
    proxy_pass http://hrm_upstream;
}

# Uploaded files: never render them as pages
location /media_files/ {
    add_header X-Content-Type-Options nosniff always;
    add_header Content-Security-Policy "default-src 'none'; sandbox" always;
    add_header Content-Disposition "attachment" always;
}
```

- **Employee documents (NID, passport scans, certificates) are served from a
  public, guessable path.** Move `emloyee_documents/` behind an authenticated
  Django view that checks the caller may see that employee, and serve the file
  with `X-Accel-Redirect` from an `internal` nginx location.
- Keep WebSocket upgrades on `/ws/` only; the frontend now authenticates them
  with a single-use ticket, so tokens no longer appear in access logs.

## Processes

- Run gunicorn/daphne/Celery/pm2 as dedicated non-root users (the deploy
  workflows currently `cd /root/...`).
- Deploys no longer run `makemigrations` on the server; migrations come from the repo.
- Keep `.env` files `chmod 600`, owned by the service user.

## Monitoring and dependencies

- Ship `authentication` logs (`LOGIN_FAILED`, `LOGIN_THROTTLED`, `PASSWORD_RESET`)
  to a place someone watches; alert on spikes.
- Sentry (or similar) with PII scrubbing (`send_default_pii=False`, strip `Authorization`,
  cookies and request bodies of `/api/auth/`).
- CI: `pip-audit` for both backends, `npm audit --omit=dev` for the frontend,
  Dependabot on all three repos, GitHub secret scanning with push protection.
- Watch the browser's `Content-Security-Policy-Report-Only` violations; when
  clean, move the full policy in `FRONTEND/next.config.mjs` to the enforced header.

## Backups

- Encrypted, off-site, daily; restore-tested monthly.
- Not in OneDrive or any personal sync folder; access limited to named admins.
