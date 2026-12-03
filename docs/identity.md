# Identity and access — how it works

This is the detailed guide to the identity module: logging in, sessions, roles and permissions, and the
safety rules around them. For the endpoint list see [api.md](api.md); for the tables see
[database.md](database.md).

Code:
- **Module:** `app/modules/identity/` — `models.py`, `repository.py`, `service.py`, `router.py`, `schemas.py`, `permissions-seed.json`.
- **Shared pieces:** `app/core/deps.py` (current user), `app/core/permissions.py` (`require_permission`), `app/core/security.py`
  (hashing, policy, tokens), `app/core/audit.py`, `app/cli.py` (bootstrap commands).
- **Tests:** `tests/test_identity.py`.

The design follows the HST identity-service, simplified:
- one company, so no tenants;
- no branches, regions or scopes;
- access is roles → permissions, and nothing else.

## 1. Who can log in

| `user_type` | Who | Created by |
| --- | --- | --- |
| `staff` | Arki employees | An admin (`POST /users`) or the CLI (first Super Admin) |
| `customer` | Customers using the portal | An admin today; self sign-up with OTP is planned |

A user has an email, a phone, or both, and at least one is required. Each is unique among users that
aren't deleted. Emails are stored in lowercase, and login by email ignores case.

## 2. Login

`POST /api/v1/public/auth/login` with `{"login": "<email or phone>", "password": "...", "remember_device": false}`.

```mermaid
flowchart TD
  A[POST /public/auth/login] --> B{User found with a password?}
  B -- no --> X1[Dummy hash check, so timing matches] --> E1[401 INVALID_CREDENTIALS]
  B -- yes --> C{Locked until later?}
  C -- yes --> E2[423 ACCOUNT_LOCKED + locked_until]
  C -- no --> D{Password correct?}
  D -- no --> F[failed count +1] --> G{5th failure?}
  G -- yes --> H[Lock 15 min] --> E2
  G -- no --> E1
  D -- yes --> I{User active?}
  I -- no --> E3[403 ACCOUNT_INACTIVE]
  I -- yes --> J[Reset counter, create session + refresh token, set cookies]
  J --> K[200 with user, permissions, password_change_required]
```

Every attempt is written to `identity.login_history` with one of these reasons:
`success`, `invalid_credentials`, `locked` or `inactive`.
- "Wrong password" and "no such user" return the same response, so an attacker cannot probe which accounts exist.
- "Inactive" is only revealed after the correct password, for the same reason.

The response includes `password_change_required: true` when either:
- an admin set the password (a new user or an admin reset), or
- the password is older than 90 days.

**The frontend must then send the user to the change-password screen.** The API does not yet block other
calls in that state (see section 10).

## 3. Tokens and cookies

| Cookie | Contents | Lifetime | Path | Flags |
| --- | --- | --- | --- | --- |
| `arkiAccessToken` | JWT (HS256) with `user_id`, `session_id`, `jti`, `user_type`, `iat`, `exp` | 10 min (`ACCESS_TOKEN_MINUTES`) | `/` | httpOnly, SameSite=Lax, Secure unless `COOKIE_SECURE=false` |
| `arkiRefreshToken` | Random 64-character token; only its SHA-256 hash is stored | Session cookie, or 30 days with "remember device" | `/api/v1/public/auth` | httpOnly, SameSite=Lax, Secure |

- `Authorization: Bearer <access JWT>` is also accepted, for tools and tests. Browsers should rely on cookies.
- Tokens are never returned in the response body and must never be stored in `localStorage`.
- The refresh cookie's path means it is only sent to the login, refresh and logout endpoints.

## 4. Sessions

Each login creates a row in `identity.sessions` (one per device) holding:
- the user agent;
- the IP address;
- the client type (from the `X-Client-Type` header: `web`, `portal`, `admin`, `field` or `mobile`; `web` by default);
- the expiry time.

| Session limit | Value | Setting |
| --- | --- | --- |
| Absolute length | 1 day; 30 days with "remember device" | `REFRESH_TOKEN_DAYS`, `REFRESH_TOKEN_REMEMBER_DAYS` |
| Idle timeout (not remembered) | 30 min without a refresh → session expires | `SESSION_IDLE_MINUTES` |

**Every protected request checks the session** (`app/core/deps.py`). Logging out, deactivating a user or
revoking a session therefore takes effect at once, without waiting for the 10-minute access token to expire.

Sessions end (`status = revoked`, with a `revoke_reason`) when:

| Event | Sessions ended | `revoke_reason` |
| --- | --- | --- |
| Logout | this one | `logout` |
| User revokes a device / all other devices | that one / all but current | `revoked_by_user` |
| Own password change | all but current | `password_changed` |
| Admin resets password | all | `password_reset` |
| Admin deactivates or deletes the user | all | `user_deactivated` / `user_deleted` |
| Admin revokes the user's sessions | all | `revoked_by_admin` |
| Refresh token reused | that one | `refresh_token_reuse` |
| Idle too long | that one | `idle_timeout` |

## 5. Refresh token rotation

The frontend calls `POST /api/v1/public/auth/refresh` when the access token expires, for example when an
API call returns 401. Each successful refresh does three things:
1. marks the old refresh token as used (`revoked_at`, `replaced_by_id`);
2. issues a new refresh token and a new access token as cookies;
3. updates `sessions.last_seen_at`, which drives the idle timeout.

**Reuse detection.** A used refresh token presented again more than 30 seconds later
(`REFRESH_REUSE_GRACE_SECONDS`) is treated as stolen: the whole session is revoked, so both the thief and
the real user must log in again. Inside the 30-second window, the request is simply rejected. This avoids
logging users out when two browser tabs refresh at the same moment.

Refresh fails with `401 SESSION_EXPIRED`, and clears the cookies, if:
- the token is unknown;
- the session is revoked or expired;
- the session has been idle too long;
- the user has been deactivated.

## 6. Permissions

**Format** is `arki.<module>.<resource>.<action>`, for example `arki.identity.user.create`.

**The catalogue** is `app/modules/identity/permissions-seed.json` (49 keys today).
`python -m app.cli sync-permissions` copies it into `identity.permissions`:
- new keys are added;
- keys removed from the file are marked `is_deprecated`, never deleted, and stop granting access at once;
- keys that return to the file are restored.

The sync is safe to run on every deploy.

**Evaluation** (`require_permission(key)` on the route):
1. A valid access token, an active session and an active user are required; otherwise `401 NOT_AUTHENTICATED`.
2. The user's effective permissions are the union of the permissions of every role assignment that is:
   - active (`user_roles.is_active`);
   - not expired (`expires_at` is empty or in the future);
   - on a role that isn't deleted.

   Deprecated permissions are left out.
3. If the key is in that set the request is allowed. Otherwise it gets `403 PERMISSION_DENIED`, with
   `details.permission`, and a warning is logged.

Permissions are loaded from the database on each request, with one indexed join. A Redis cache can be added
behind `repository.load_access` if load requires it.

**Frontend:** call `GET /api/v1/me` (or `/me/permissions`) after login and show or hide menus and buttons
from the list. The API checks every call regardless.

## 7. Roles

- A role is a named set of permissions, plus an optional `redirect_url`: the page the frontend opens after
  login.
- Users can hold several roles. A role assignment can have an expiry date.
- **Super Admin** is a system role (`is_system`):
  - created by the seed, and always holds every permission;
  - cannot be renamed or deleted, and its permissions cannot be edited by hand.
- Other roles are ordinary data that admins create. Suggested set, from the proposal:
  - General Manager;
  - Operations Manager, Field Supervisor and Field Technician;
  - Lab Officer;
  - Client Relations, Finance Officer and Finance Manager;
  - M&E Officer;
  - Content Editor;
  - Customer.
- A role cannot be deleted while users hold it (`409 ROLE_IN_USE`). Deletion is a soft delete.

## 8. Safety rules

| Rule | Error | Where |
| --- | --- | --- |
| **No privilege escalation.** You can only grant permissions you hold yourself. This applies when creating a role, adding permissions to it, or giving someone a role. | `403 PRIVILEGE_ESCALATION` with `details.permissions` | `service._ensure_can_grant` |
| **At least one active Super Admin.** The last Super Admin cannot be deactivated, deleted or lose the role. | `409 LAST_SUPER_ADMIN` | `service._ensure_not_last_super_admin` |
| **No self-lockout.** You cannot deactivate or delete your own account. | `409 CANNOT_CHANGE_SELF` | `service.set_user_active`, `delete_user` |
| **System roles are fixed.** | `409 SYSTEM_ROLE` | role update, delete and permission edits |
| **Unknown keys are rejected.** Unknown or deprecated permission keys are refused. | `422 UNKNOWN_PERMISSION` | `service._resolve_permissions` |

## 9. Passwords

| Rule | Value |
| --- | --- |
| Hashing | Argon2id (`argon2-cffi` defaults), run off the event loop |
| Policy | 8–128 characters, at least one letter and one digit, not equal to your email or phone → `422 PASSWORD_POLICY` with `details.rules` |
| History | Cannot reuse any of the last 5 passwords → `422 PASSWORD_REUSED` |
| Maximum age | 90 days, after which login returns `password_change_required` |
| Lockout | 5 wrong passwords → locked for 15 minutes (`423 ACCOUNT_LOCKED`) |
| Admin-set passwords | New users and admin resets get `must_change_password = true`; an admin reset also logs the user out everywhere |

The constants are in `app/core/security.py`.

## 10. Planned (not built yet)

| Feature | Notes |
| --- | --- |
| Customer self sign-up | `POST /public/auth/sign-up` with phone/email OTP; gives the `is_default` role. Needs the `auth_tokens` table and notifications (build step 7). |
| OTP login, email verification, forgot/reset password | `auth_tokens` table: purpose, hash, expiry, attempts |
| MFA (TOTP) | `mfa_methods` table; `pyotp` is already a dependency |
| Enforce `must_change_password` in the API | Block everything except `/me`, password change and logout until it is changed |
| Client-type and owner rules | Columns `allowed_client_types` and `is_allowed_for_owner` exist; not checked yet |
| Proxy login ("log in as") | Super Admin only, audit `proxied_by` |
| Rate limiting | Login 5/min per IP via Redis |
| Real client IP behind a proxy | Read `X-Forwarded-For` only from the trusted reverse proxy (uvicorn `--proxy-headers --forwarded-allow-ips`) |

## 11. Audit trail

Every administrative change writes a row to `core.audit_logs`, holding:
- who did it, the action and the entity;
- before and after values;
- the IP address.

Passwords and tokens are never recorded. To read the trail, use `GET /api/v1/audit-logs`
(`arki.identity.audit-log.read`): filters `entity`, `entity_id`, `actor_id`, `action`, `date_from`, `date_to`
(inclusive UTC days); each row has `actor_name` ("First Last", or null for system actions). `GET /audit-logs/filters`
returns the distinct entities and actions for the filter drop-downs. CMS actions are listed in [cms.md](cms.md).

| Action | When |
| --- | --- |
| `user.create_super_admin` | CLI bootstrap |
| `user.create`, `user.update`, `user.delete` | User management |
| `user.activate`, `user.deactivate` | Activation |
| `user.password_reset` | Admin password reset |
| `user.roles_set` | Roles replaced |
| `user.sessions_revoke` | Admin ended a user's sessions |
| `user.profile_update` | User edited their own profile |
| `auth.password_change` | User changed their own password |
| `role.create`, `role.update`, `role.delete` | Role management |
| `role.permissions_assign`, `role.permissions_remove`, `role.users_assign` | Role contents |

## 12. Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `JWT_SECRET` | `change-me` | **Must** be a long random value in every real environment |
| `ACCESS_TOKEN_MINUTES` | 10 | Access JWT lifetime |
| `REFRESH_TOKEN_DAYS` | 1 | Session length without "remember device" |
| `REFRESH_TOKEN_REMEMBER_DAYS` | 30 | Session length with "remember device" |
| `SESSION_IDLE_MINUTES` | 30 | Idle timeout for sessions that aren't remembered |
| `REFRESH_REUSE_GRACE_SECONDS` | 30 | Window in which a reused refresh token is rejected without ending the session |
| `COOKIE_SECURE` | `true` | Set `false` only for local `http://localhost` |
| `CORS_ORIGINS` | `http://localhost:3000` | Frontend origins allowed to send cookies |

## 13. Frontend integration checklist

1. Call the API with `credentials: "include"`, so cookies are sent. The frontend origin must be in `CORS_ORIGINS`.
2. Send `X-Client-Type`:
   - `admin` from the admin app;
   - `portal` from the customer portal;
   - `field` from the technician PWA.
3. After login:
   - if `password_change_required`, go to the change-password page;
   - otherwise go to the first role's `redirect_url`, or the dashboard.
4. On any `401`:
   - call `POST /public/auth/refresh` once, then retry the request;
   - if refresh also returns `401`, go to the login page.
5. Build menus from `user.permissions` (in the login response, or from `GET /me`).
6. To log out, call `POST /public/auth/logout`, then clear client state.

## 14. Tests

`tests/test_identity.py` covers:

| Area | Covered |
| --- | --- |
| Login | Success, email case, identical errors for a wrong password and an unknown user, 5-strike lockout and login history, validation error shape |
| Sessions | Refresh rotation and reuse detection, idle timeout, logout, listing and revoking other devices |
| Permissions | 403 without a role, a role granting exactly its keys, privilege escalation, unknown keys, expired assignments, deprecated keys, idempotent sync |
| Users | CRUD and search, pagination, soft delete freeing the email, deactivation logging the user out, self-protection, last Super Admin, admin password reset |
| Passwords | Wrong current password, policy, reuse, other devices logged out, 90-day expiry |
| Roles | Lifecycle, role in use, system role protection, catalogue |
| Audit | Admin changes recorded, no passwords in audit rows |

Unit tests run on in-memory SQLite. The Alembic migration and an end-to-end login were checked against
PostgreSQL. To repeat that check, see [setup.md](setup.md), "Check migrations against PostgreSQL".
