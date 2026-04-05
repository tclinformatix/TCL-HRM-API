# Microservice Authentication — HRM (Auth Provider)

HRM is the **central identity authority** for the entire NEXORA platform.
Every other service validates user JWTs and service-to-service calls against HRM.

---

## Table of Contents

1. [Architecture Overview](#1-architecture-overview)
2. [How User Authentication Works](#2-how-user-authentication-works)
3. [How Service-to-Service Authentication Works](#3-how-service-to-service-authentication-works)
4. [Token Validation Endpoint](#4-token-validation-endpoint)
5. [Security Model](#5-security-model)
6. [Configuration Reference](#6-configuration-reference)
7. [Adding a New Microservice](#7-adding-a-new-microservice)
8. [Key Files](#8-key-files)

---

## 1. Architecture Overview

```
┌───────────────────────────────────────────────────────────────┐
│                    HRM  (Port 8000)                           │
│                                                               │
│  ┌─────────────────────┐   ┌──────────────────────────────┐  │
│  │   User Auth (JWT)   │   │  Service Auth (HMAC-SHA256)  │  │
│  │                     │   │                              │  │
│  │  POST /api/auth/    │   │  POST /api/auth/service/     │  │
│  │       login/        │   │       validate-token/        │  │
│  │  POST /api/auth/    │   │                              │  │
│  │       signup/       │   │  Validates:                  │  │
│  │  etc.               │   │  • Service is whitelisted    │  │
│  └─────────────────────┘   │  • HMAC signature matches    │  │
│                             │  • Timestamp within 5 min   │  │
│                             │  • JWT is valid & user OK   │  │
│                             └──────────────────────────────┘  │
└───────────────────────────────────────────────────────────────┘
         ▲                              ▲
         │ Bearer <JWT>                 │ Signed service request
         │                             │
   ┌─────┴──────┐               ┌──────┴──────┐
   │  Frontend  │               │  ERP / AI   │
   │  (browser) │               │  services   │
   └────────────┘               └─────────────┘
```

HRM issues JWTs to users.
When any downstream service receives a request carrying that JWT, it calls HRM's
`/api/auth/service/validate-token/` to verify it.  The call itself is authenticated
with an HMAC-SHA256 signature so only whitelisted services can use the endpoint.

---

## 2. How User Authentication Works

### 2.1 Signup & Verification

```
Client                          HRM
  │                              │
  │── POST /api/auth/signup/ ───▶│  Creates HRMUser (unverified)
  │                              │  Sends 6-digit code to email(s)
  │◀─ { detail: "code sent" } ──│
  │                              │
  │── POST /api/auth/verify- ───▶│  Validates 6-digit code
  │         email/               │  Marks user verified
  │◀─ { access, refresh } ──────│  Returns JWT pair
```

### 2.2 Login

```
Client                          HRM
  │                              │
  │── POST /api/auth/login/ ────▶│  1. Lookup user by employee_id / email / username
  │   { employee_id, password }  │  2. Check is_verified, is_active ("Active")
  │                              │  3. Validate password
  │◀─ { access, refresh,        │  4. Update last_login
  │      user_data }  ──────────│  5. Return JWT pair + user profile
```

### 2.3 JWT Token Details

| Setting | Value (dev) |
|---------|-------------|
| Algorithm | HS256 |
| Access token lifetime | 60 days |
| Refresh token lifetime | 90 days |
| Rotation | Enabled (refresh rotates on use) |
| Blacklist | Enabled (old refresh tokens blacklisted) |
| Claim: user ID | `user_id` |

---

## 3. How Service-to-Service Authentication Works

### 3.1 The HMAC Signature Protocol

Every service-to-service request to HRM must include three headers:

```
X-Service-Name:      <service_name>          # e.g. "erp_service" or "agentic_ai"
X-Service-Signature: <hmac_hex>              # HMAC-SHA256 signature
X-Timestamp:         <unix_timestamp_float>  # e.g. "1712345678.123"
```

**Signature construction:**

```python
message   = f"{service_name}:{timestamp}:{request_body_as_json_string}"
signature = HMAC-SHA256(SERVICE_AUTH_SECRET, message).hexdigest()
```

**HRM validation steps:**

1. Reject if `X-Service-Name` is not in `ALLOWED_SERVICES`
2. Reject if `|now - X-Timestamp| > 300 seconds` (replay attack prevention)
3. Reconstruct expected signature using `SERVICE_AUTH_SECRET`
4. Compare with `hmac.compare_digest()` (timing-safe)
5. Reject on mismatch

### 3.2 ServiceAuthentication DRF Class

Defined in `microservice_auth/authentication.py`.
Any view decorated with `ServiceAuthentication` receives a `ServiceUser` proxy
(not a real database user) that has `request.service_name` set and passes all
permission checks by default.

### 3.3 ServiceOrUserAuthentication

Also in `microservice_auth/authentication.py`.  Tries service auth first, falls
back to user JWT auth.  Use on endpoints that must accept both humans and
automated service calls.

---

## 4. Token Validation Endpoint

```
POST /api/auth/service/validate-token/
```

**Required headers:**

```
Authorization:       (not required — service auth uses custom headers)
Content-Type:        application/json
X-Service-Name:      agentic_ai          ← must be in ALLOWED_SERVICES
X-Service-Signature: <hmac_sha256_hex>
X-Timestamp:         <unix_float>
```

**Request body:**

```json
{ "token": "<HRM_JWT_access_token>" }
```

**Success response (200):**

```json
{
  "valid": true,
  "user_id": "550e8400-e29b-41d4-a716-446655440000",
  "username": "EMP001",
  "email": "john@company.com",
  "employee_id": "EMP001",
  "company_reference_id": "uuid",
  "location_reference_id": "uuid",
  "is_admin": false,
  "is_blocked": false,
  "is_verified": true,
  "is_staff": false,
  "is_superuser": false,
  "is_active": true,
  "permissions": ["view_reports", "apply_leave"],
  "groups": ["employee"]
}
```

**Failure response (401):**

```json
{ "valid": false, "error": "Token is invalid or expired" }
```

**Caching:** HRM caches the result in Redis for `AUTH_CACHE_TTL` seconds
(default 300 s) keyed by `token_validation:<sha256(token)>`.

---

## 5. Security Model

| Threat | Mitigation |
|--------|-----------|
| Forged service requests | HMAC-SHA256 with shared secret — only whitelisted services that know the secret can produce a valid signature |
| Replay attacks | `X-Timestamp` must be within ±5 minutes of server time |
| Timing attacks on HMAC comparison | `hmac.compare_digest()` used throughout |
| User enumeration during password reset | Endpoint always returns 200 regardless of whether user exists |
| Expired / revoked tokens | Token blacklist table; cache TTL ≤ 5 min so revoked tokens stop working quickly |
| Unauthorized services | `ALLOWED_SERVICES` whitelist checked before any signature validation |
| Man-in-the-middle | `verify=True` on all outgoing requests; use HTTPS in production |

---

## 6. Configuration Reference

### `.env` (HRM)

```ini
# Django
SECRET_KEY = '...'

# Microservice auth
SERVICE_AUTH_SECRET = 'shared_hmac_secret_known_to_all_services'

# Whitelist — JSON array of service names allowed to call validate-token
ALLOWED_SERVICES = '["erp_service","agentic_ai"]'

# Per-direction secrets (used by HRM when IT calls other services)
SERVICE_SECRET_HRM_TO_ERP = '...'
SERVICE_SECRET_ERP_TO_HRM = '...'   # reference — ERP uses this to call HRM

# Cache
AUTH_CACHE_TTL     = '300'   # seconds
AUTH_REQUEST_TIMEOUT = '85'

# Webhooks (HRM → ERP push notifications)
DEV_ERP_WEBHOOK_URL  = 'http://127.0.0.1:8002/api/sync_consumer/webhook/'
PROD_ERP_WEBHOOK_URL = 'https://erp-api.tclinformatix.com/api/sync_consumer/webhook/'
```

### `settings/base.py` (key service settings)

```python
SERVICE_AUTH_SECRET = os.environ.get('SERVICE_AUTH_SECRET')
ALLOWED_SERVICES    = _as_list(os.getenv('ALLOWED_SERVICES'))
```

---

## 7. Adding a New Microservice

1. **Pick a service name** — e.g. `new_service`.

2. **Add to HRM's whitelist** in `.env`:
   ```ini
   ALLOWED_SERVICES = '["erp_service","agentic_ai","new_service"]'
   ```
   Restart HRM for the change to take effect.

3. **Configure the new service** to send the correct headers when calling HRM:
   ```python
   SERVICE_NAME        = 'new_service'
   SERVICE_AUTH_SECRET = '<same shared secret>'    # from HRM's SERVICE_AUTH_SECRET
   HRM_AUTH_URL        = 'http://<hrm_host>/api/auth/service/validate-token/'
   ```

4. **Copy the auth module** pattern from either ERP or Agentic AI depending on
   whether the service needs a local employee database (ERP pattern) or relies
   entirely on live token validation (Agentic AI pattern).

5. **No HRM code changes are needed** beyond the whitelist update.

---

## 8. Key Files

| File | Role |
|------|------|
| `authentication/views.py` | All user-facing auth endpoints |
| `authentication/models.py` | `HRMUser`, `VerificationCode`, `AuthenticationLog` |
| `authentication/utils/service_auth.py` | `/api/auth/service/validate-token/` implementation |
| `microservice_auth/authentication.py` | `ServiceAuthentication`, `ServiceOrUserAuthentication` DRF classes |
| `microservice_auth/config.py` | Settings helper (`get_default_settings`) |
| `microservice_auth/registry.py` | Dynamic service discovery and secret lookup |
| `microservice_auth/client.py` | `ServiceClient` — makes signed requests to other services |
| `microservice_auth/models.py` | `Service`, `ServiceEndpoint`, `ServiceCredential`, `ServiceRequestLog` |
| `authentication/urls.py` | URL routing for all auth endpoints |
| `tcl_hrm_api/settings/base.py` | `SERVICE_AUTH_SECRET`, `ALLOWED_SERVICES` |
