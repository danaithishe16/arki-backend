# API reference — Arki backend

Base URL: `/api/v1` · JSON over HTTPS · Interactive docs (staff only in production): `/api/v1/docs`

Status column: **live** = implemented in this repo now · **planned** = contract agreed, not built yet.
When you implement or change an endpoint, update this file in the same change.

## Conventions

| Topic | Rule |
| --- | --- |
| Auth | Cookies `arkiAccessToken` (JWT, 10 min) + `arkiRefreshToken` (rotating). `Authorization: Bearer <jwt>` also accepted for tools/tests. |
| Public routes | Under `/public/...`; no login needed. Everything else needs a session **and** a permission. |
| Permissions | Each route lists its key, `arki.<module>.<resource>.<action>`. Missing key → `403 PERMISSION_DENIED`. |
| Errors | `{"code": "PERMISSION_DENIED", "message": "...", "details": {}}`. Codes: `NOT_AUTHENTICATED` 401, `PERMISSION_DENIED` 403, `NOT_FOUND` 404, `VALIDATION_ERROR` 422, `CONFLICT` 409, `RATE_LIMITED` 429, `NOT_IMPLEMENTED` 501. |
| Lists | Query `page` (1-based), `page_size` (≤100), `sort` (`field` or `-field`), `q`, filters incl. `fiscal_year_id`. Response `{"items": [...], "total": 0, "page": 1}`. |
| Writes | Optional `Idempotency-Key` header; every change is audit-logged. |
| Rate limits | Login 5/min per IP; AI 60 messages/hour per user. |
| IDs, dates | UUID strings; ISO 8601 UTC timestamps; money as decimal string in ETB. |

## System

| Method | Path | Permission | Status | Notes |
| --- | --- | --- | --- | --- |
| GET | `/health` (no prefix) | public | live | `{"status":"ok"}` |

## Auth (public)

| Method | Path | Status | Notes |
| --- | --- | --- | --- |
| POST | `/public/auth/sign-up` | planned | Customer sign-up; sends phone/email OTP |
| POST | `/public/auth/login` | stub (501) | Body `{login, password, remember_device}`. Results: `success`, `invalid_credentials`, `verification_required`, `mfa_required`, `locked`, `inactive`, `password_change_required` |
| POST | `/public/auth/refresh` | planned | Rotates refresh token |
| POST | `/public/auth/logout` | planned | Revokes session |
| POST | `/public/auth/otp/request`, `/public/auth/otp/verify` | planned | Passwordless customer login |
| POST | `/public/auth/email-verification/verify` | planned | |
| POST | `/public/auth/password/forgot`, `/password/reset`, `/password/set` | planned | `set` = first login of admin-created staff |
| POST | `/public/auth/mfa/challenge`, `/public/auth/mfa/verify` | planned | |

## Me

| Method | Path | Permission | Status |
| --- | --- | --- | --- |
| GET | `/me` | logged in | live (returns id, user_type, permissions) |
| PUT | `/me/profile` | logged in | planned |
| GET | `/me/permissions` | logged in | planned |
| GET | `/me/security/sessions` | logged in | planned |
| POST | `/me/security/sessions/revoke`, `/me/security/sessions/revoke-all-others` | logged in | planned |
| POST | `/me/security/password/change` | logged in | planned |
| POST | `/me/security/mfa/enable`, `/disable`, `/verify` | logged in | planned |
| GET | `/me/login-history` | logged in | planned |
| GET/PUT | `/me/notification-preferences` | logged in | planned |

## Users, roles, permissions

| Method | Path | Permission | Status |
| --- | --- | --- | --- |
| GET/POST | `/users` | `arki.identity.user.read` / `.create` | planned |
| GET/PUT/DELETE | `/users/{id}` | `arki.identity.user.read` / `.update` / `.delete` | planned |
| POST | `/users/{id}/activate`, `/users/{id}/deactivate` | `arki.identity.user.update` | planned |
| POST | `/users/{id}/password/reset` | `arki.identity.user.update` | planned |
| GET/PUT | `/users/{id}/roles` | `arki.identity.role-permission.assign` | planned |
| POST | `/users/{id}/sessions/revoke` | `arki.identity.session.revoke` | planned |
| GET/POST | `/roles` | `arki.identity.role.read` / `.create` | planned |
| GET/PUT/DELETE | `/roles/{id}` | `arki.identity.role.read` / `.update` / `.delete` | planned |
| POST | `/roles/{id}/permissions/assign`, `/roles/{id}/permissions/remove` | `arki.identity.role-permission.assign` | planned |
| POST | `/roles/{id}/users/assign` | `arki.identity.role-permission.assign` | planned |
| GET | `/permissions` | `arki.identity.role.read` | planned |
| POST | `/auth/proxy-login`, `/auth/return-to-account` | super admin only | planned |
| GET | `/audit-logs`, `/login-history` | `arki.identity.audit-log.read` | planned |

## Services (catalogue)

| Method | Path | Permission | Status |
| --- | --- | --- | --- |
| GET | `/public/services` | public | planned |
| GET/POST | `/services` | `arki.services.service.create` (POST) | planned |
| GET/PUT | `/services/{id}` | `arki.services.service.update` | planned |
| GET/PUT | `/services/{id}/form-schema` | `arki.services.form-schema.update` | planned (versioned) |
| GET/PUT | `/services/{id}/price-items` | `arki.services.price-list.update` | planned |

## Customers

| Method | Path | Permission | Status |
| --- | --- | --- | --- |
| GET/POST | `/customers` | `arki.customers.customer.read` / `.create` | planned |
| GET/PUT | `/customers/{id}` | `arki.customers.customer.read` / `.update` | planned |
| GET/POST | `/customers/{id}/sites` | `arki.customers.customer.update` | planned |
| GET/POST | `/sites/{id}/assets` | `arki.customers.asset.update` | planned |
| GET | `/customers/{id}/history?fiscal_year_id=` | `arki.customers.customer.read` | planned |
| GET | `/customers/duplicates` | `arki.customers.customer.merge` | planned |
| POST | `/customers/merge` | `arki.customers.customer.merge` | planned |
| POST | `/customers/import` | `arki.customers.customer.create` | planned |
| GET | `/customers/export` | `arki.customers.customer.export` | planned |

## Service requests and field jobs

| Method | Path | Permission | Status |
| --- | --- | --- | --- |
| POST | `/public/service-requests` | public (creates lead customer) | planned |
| GET/POST | `/service-requests` | `arki.requests.service-request.read` / `.create` | planned |
| GET/PUT | `/service-requests/{id}` | `arki.requests.service-request.read` / `.update` | planned |
| POST | `/service-requests/{id}/status` | `arki.requests.service-request.update` | planned — body `{status: new\|scheduled\|completed\|cancelled, note}` |
| POST | `/service-requests/{id}/assign` | `arki.requests.service-request.assign` | planned |
| GET/POST | `/service-requests/{id}/attachments` | `arki.requests.service-request.update` | planned |
| GET | `/service-requests/{id}/timeline` | `arki.requests.service-request.read` | planned |
| GET | `/jobs` (list / calendar) | `arki.requests.service-request.read` | planned |
| POST | `/jobs/{id}/check-in`, `/check-out`, `/checklist`, `/photos`, `/signature` | `arki.requests.job.execute` | planned |
| GET/POST/PUT | `/teams` | `arki.requests.service-request.assign` | planned |
| POST | `/field/sync` | `arki.requests.job.execute` | planned (offline batch) |

## Lab and certificates

| Method | Path | Permission | Status |
| --- | --- | --- | --- |
| GET/POST | `/samples` | `arki.lab.sample.create` | planned |
| PUT | `/samples/{id}/results` | `arki.lab.result.update` | planned |
| POST | `/certificates/{id}/approve` | `arki.lab.certificate.approve` | planned |
| GET | `/certificates/{id}/pdf` | owner or `arki.lab.result.update` | planned |
| GET | `/public/certificates/verify/{qr_token}` | public | planned |

## Finance

| Method | Path | Permission | Status |
| --- | --- | --- | --- |
| GET/POST | `/quotations` | `arki.finance.quotation.create` | planned |
| POST | `/quotations/{id}/send` | `arki.finance.quotation.create` | planned |
| POST | `/quotations/{id}/accept`, `/reject` | owner (customer) | planned |
| GET/POST | `/invoices` | `arki.finance.invoice.approve` | planned |
| GET | `/invoices/{id}/pdf` | owner or finance | planned |
| GET/POST | `/payments` | `arki.finance.payment.create` | planned |
| GET/POST/PUT | `/fiscal-years` | `arki.finance.fiscal-year.close` | planned |
| POST | `/fiscal-years/{id}/close` | `arki.finance.fiscal-year.close` | planned |

## CMS and public website

| Method | Path | Permission | Status |
| --- | --- | --- | --- |
| POST | `/public/contact` | public | **live** — body `{name, email, phone, subject, message}` (same fields as the website form) → `202 {"status":"received"}` |
| GET | `/public/pages/{slug}`, `/public/menus`, `/public/settings` | public | planned |
| GET/POST/PUT | `/cms/pages`, `/cms/pages/{id}` | `arki.cms.page.update` | planned |
| GET | `/cms/pages/{id}/versions` | `arki.cms.page.update` | planned |
| POST | `/cms/pages/{id}/publish` | `arki.cms.content.publish` | planned |
| CRUD | `/cms/menus` | `arki.cms.menu.update` | planned |
| CRUD | `/cms/media`, `/cms/posts`, `/cms/faqs`, `/cms/testimonials`, `/cms/partners`, `/cms/team` | `arki.cms.page.update` | planned |
| GET/PUT | `/cms/settings` | `arki.cms.settings.update` | planned |

## Notifications

| Method | Path | Permission | Status |
| --- | --- | --- | --- |
| CRUD | `/notifications/providers` (+ `POST /{id}/test`) | `arki.notifications.provider.update` | planned |
| GET | `/notifications/events` | `arki.notifications.rule.update` | planned |
| CRUD | `/notifications/templates` (+ `POST /{id}/preview`) | `arki.notifications.template.update` | planned |
| CRUD | `/notifications/rules` | `arki.notifications.rule.update` | planned |
| GET | `/notifications/logs` (+ `POST /{id}/resend`) | `arki.notifications.rule.update` | planned |
| POST | `/notifications/broadcasts` | `arki.notifications.broadcast.execute` | planned |

## AI assistant

| Method | Path | Permission | Status |
| --- | --- | --- | --- |
| POST | `/ai/chat` (SSE stream) | public mode: none; customer/staff: `arki.ai.chat.execute` / `arki.ai.staff-copilot.execute` | planned |
| GET | `/ai/conversations` | `arki.ai.chat.execute` | planned |
| POST | `/ai/conversations/{id}/feedback`, `/handover` | `arki.ai.chat.execute` | planned |
| CRUD | `/ai/knowledge` (+ `POST /{id}/reindex`) | `arki.ai.knowledge.update` | planned |
| GET | `/ai/analytics` | `arki.ai.knowledge.update` | planned |

## Reports

| Method | Path | Permission | Status |
| --- | --- | --- | --- |
| GET | `/reports/dashboard?fiscal_year_id=` | `arki.reports.dashboard.read` | planned |
| GET | `/reports/requests`, `/reports/revenue`, `/reports/lab`, `/reports/satisfaction` | `arki.reports.dashboard.read` | planned |
| GET | `/reports/{name}/export` (xlsx/pdf) | `arki.reports.report.export` | planned |

## Webhooks (inbound)

| Method | Path | Status |
| --- | --- | --- |
| POST | `/webhooks/sms/delivery` | planned (provider signature checked) |
| POST | `/webhooks/payments/{provider}` | planned (Telebirr / Chapa, signature checked) |

## Permission catalogue

The full list is `app/modules/identity/permissions-seed.json`. Actions used: `create`, `read`, `update`, `delete`,
`approve`, `assign`, `merge`, `export`, `execute`, `publish`, `close`.
