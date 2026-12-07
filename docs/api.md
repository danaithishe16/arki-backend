# API reference — Arki backend

Base URL: `/api/v1` · JSON over HTTPS · Interactive docs (staff only in production): `/api/v1/docs`

Status column: **live** = implemented in this repo now · **planned** = contract agreed, not built yet.
When you implement or change an endpoint, update this file in the same change.

## Conventions

| Topic | Rule |
| --- | --- |
| Auth | Cookies `arkiAccessToken` (JWT, 10 min) + `arkiRefreshToken` (rotating). `Authorization: Bearer <jwt>` also accepted for tools/tests. Details: [identity.md](identity.md). |
| Client type | Optional header `X-Client-Type: web \| portal \| admin \| field \| mobile` (stored on the session). |
| Public routes | Under `/public/...`; no login needed. Everything else needs a session **and** a permission. |
| Permissions | Each route lists its key, `arki.<module>.<resource>.<action>`. Missing key → `403 PERMISSION_DENIED`. |
| Errors | `{"code": "PERMISSION_DENIED", "message": "...", "details": {}}`; full list in [Errors](#errors) below. |
| Lists | Query `page` (1-based, default 1), `page_size` (default 20, max 100), `q`, filters (incl. `fiscal_year_id` on business lists); `sort` planned. Response `{"items": [...], "total": 0, "page": 1, "page_size": 20}`. |
| Writes | Optional `Idempotency-Key` header; every change is audit-logged. |
| Rate limits | Planned: login 5/min per IP; AI 60 messages/hour per user. (Per-account lockout after 5 wrong passwords is live.) |
| IDs, dates | UUID strings; ISO 8601 UTC timestamps; money as decimal string in ETB. |

## System

| Method | Path | Permission | Status | Notes |
| --- | --- | --- | --- | --- |
| GET | `/health` (no prefix) | public | live | `{"status":"ok"}` |

## Auth (public)

| Method | Path | Status | Request → response |
| --- | --- | --- | --- |
| POST | `/public/auth/login` | **live** | `{login, password, remember_device?}` → `200 {result:"success", password_change_required, access_token_expires_in, user:{...me}}`, plus cookies. Errors: `INVALID_CREDENTIALS` 401, `ACCOUNT_LOCKED` 423 (`details.locked_until`), `ACCOUNT_INACTIVE` 403 |
| POST | `/public/auth/refresh` | **live** | Refresh cookie → `200 {result:"success", access_token_expires_in}`, plus new cookies (rotation). Error: `SESSION_EXPIRED` 401 (cookies cleared) |
| POST | `/public/auth/logout` | **live** | → `204`; session revoked, cookies cleared. Always succeeds |
| POST | `/public/auth/sign-up` | planned | Customer sign-up; sends a phone/email OTP |
| POST | `/public/auth/otp/request`, `/public/auth/otp/verify` | planned | Passwordless customer login |
| POST | `/public/auth/email-verification/verify` | planned | |
| POST | `/public/auth/password/forgot`, `/password/reset` | planned | Reset by an email or SMS link |
| POST | `/public/auth/mfa/challenge`, `/public/auth/mfa/verify` | planned | |

## Me (any logged-in user)

| Method | Path | Status | Request → response |
| --- | --- | --- | --- |
| GET | `/me` | **live** | → `{id, first_name, last_name, email, phone, user_type, language, avatar_url, is_active, roles:[{id,name,redirect_url}], must_change_password, last_login_at, created_at, permissions:[...]}` |
| GET | `/me/permissions` | **live** | → `["arki.identity.user.read", ...]` |
| PUT | `/me/profile` | **live** | `{first_name?, last_name?, language?: en\|am, avatar_url?}` → me |
| POST | `/me/security/password/change` | **live** | `{current_password, new_password}` → `204`; other devices are logged out. Errors: `INVALID_PASSWORD` 400, `PASSWORD_POLICY` 422, `PASSWORD_REUSED` 422 |
| GET | `/me/security/sessions` | **live** | → `[{id, device, ip, client_type, remember, created_at, last_seen_at, expires_at, is_current}]` |
| POST | `/me/security/sessions/revoke` | **live** | `{session_id}` → `204` (own sessions only) |
| POST | `/me/security/sessions/revoke-all-others` | **live** | → `{revoked: n}` |
| GET | `/me/login-history` | **live** | Paged → `{items:[{at, success, reason, ip, user_agent, client_type}], ...}` |
| POST | `/me/security/mfa/enable`, `/disable`, `/verify` | planned | |
| GET/PUT | `/me/notification-preferences` | planned | |

## Users, roles, permissions, audit (admin)

| Method | Path | Permission | Status | Notes |
| --- | --- | --- | --- | --- |
| GET | `/users` | `arki.identity.user.read` | **live** | Paged. Filters: `q` (name, email or phone), `user_type`, `is_active`, `role_id` |
| POST | `/users` | `arki.identity.user.create` | **live** | `{first_name, last_name, email?, phone?, user_type: staff\|customer, language, password, role_ids[]}` → `201` user. Email or phone is required; the password is temporary. Errors: `USER_EXISTS` 409, `ROLE_NOT_FOUND` 404, `PRIVILEGE_ESCALATION` 403, `PASSWORD_POLICY` 422 |
| GET | `/users/{id}` | `arki.identity.user.read` | **live** | |
| PUT | `/users/{id}` | `arki.identity.user.update` | **live** | Any of `first_name, last_name, email, phone, language, avatar_url`. Error: `USER_EXISTS` 409 |
| DELETE | `/users/{id}` | `arki.identity.user.delete` | **live** | Soft delete; sessions ended → `204`. Errors: `CANNOT_CHANGE_SELF`, `LAST_SUPER_ADMIN` 409 |
| POST | `/users/{id}/activate`, `/users/{id}/deactivate` | `arki.identity.user.update` | **live** | Deactivating ends all sessions. Errors: `CANNOT_CHANGE_SELF`, `LAST_SUPER_ADMIN` 409 |
| POST | `/users/{id}/password/reset` | `arki.identity.user.update` | **live** | `{new_password}` → `204`. The user must change it at next login, and their sessions are ended |
| GET | `/users/{id}/roles` | `arki.identity.user.read` | **live** | Returns the user, with `roles` |
| PUT | `/users/{id}/roles` | `arki.identity.role-permission.assign` | **live** | `{role_ids[]}` replaces all roles. Errors: `ROLE_NOT_FOUND`, `PRIVILEGE_ESCALATION`, `LAST_SUPER_ADMIN` |
| POST | `/users/{id}/sessions/revoke` | `arki.identity.session.revoke` | **live** | → `{revoked: n}` |
| GET | `/roles` | `arki.identity.role.read` | **live** | → `[{id, name, description, redirect_url, is_system, is_default, permission_keys[], user_count, created_at}]` |
| POST | `/roles` | `arki.identity.role.create` | **live** | `{name, description?, redirect_url?, permission_keys[]}` → `201`. Errors: `ROLE_EXISTS` 409, `UNKNOWN_PERMISSION` 422, `PRIVILEGE_ESCALATION` 403 |
| GET | `/roles/{id}` | `arki.identity.role.read` | **live** | |
| PUT | `/roles/{id}` | `arki.identity.role.update` | **live** | `{name?, description?, redirect_url?}`. Errors: `SYSTEM_ROLE` (rename), `ROLE_EXISTS` 409 |
| DELETE | `/roles/{id}` | `arki.identity.role.delete` | **live** | Soft delete. Errors: `SYSTEM_ROLE`, `ROLE_IN_USE` 409 |
| POST | `/roles/{id}/permissions/assign` | `arki.identity.role-permission.assign` | **live** | `{keys[]}`. Errors: `SYSTEM_ROLE`, `UNKNOWN_PERMISSION`, `PRIVILEGE_ESCALATION` |
| POST | `/roles/{id}/permissions/remove` | `arki.identity.role-permission.assign` | **live** | `{keys[]}`. Error: `SYSTEM_ROLE` |
| POST | `/roles/{id}/users/assign` | `arki.identity.role-permission.assign` | **live** | `{user_ids[]}`. Error: `PRIVILEGE_ESCALATION` |
| GET | `/permissions` | `arki.identity.role.read` | **live** | Catalogue `[{key, module, resource, action, description, is_deprecated}]`; add `?include_deprecated=true` to include deprecated keys |
| GET | `/audit-logs` | `arki.identity.audit-log.read` | **live** | Paged, newest first. Filters: `entity`, `entity_id`, `actor_id`, `action`, `date_from`, `date_to` (dates, inclusive, UTC days of `at`) → `{items:[{id, actor_id, actor_name, action, entity, entity_id, before, after, ip, at}], ...}`; `actor_name` is "First Last" or null |
| GET | `/audit-logs/filters` | `arki.identity.audit-log.read` | **live** | → `{entities:[...], actions:[...]}` distinct values, sorted (for filter drop-downs) |
| POST | `/auth/proxy-login`, `/auth/return-to-account` | Super Admin only | planned | |

## Services (catalogue)

Details, form format and rules: [services.md](services.md). Money is a decimal **string** in ETB.

| Method | Path | Permission | Status |
| --- | --- | --- | --- |
| GET | `/public/services` | public | live — active services, current form, today's prices |
| GET | `/public/services/{code}` | public | live — 404 if unknown or inactive |
| GET | `/services?q=&category=&is_active=&page=&page_size=` | `arki.services.service.read` | live — `Page[ServiceOut]`; `q` searches code, name and short name (English or Amharic) |
| POST | `/services` | `arki.services.service.create` | live — 201; `SERVICE_CODE_EXISTS` (409) |
| GET | `/services/{id}` | `arki.services.service.read` | live |
| PUT | `/services/{id}` | `arki.services.service.update` | live — send only changed fields; `code` cannot change |
| POST | `/services/{id}/activate`, `/services/{id}/deactivate` | `arki.services.service.update` | live |
| GET | `/services/{id}/form-schema` | `arki.services.service.read` | live — current version; 404 if none |
| PUT | `/services/{id}/form-schema` | `arki.services.form-schema.update` | live — body `{fields: [...]}`; saves version n+1 |
| GET | `/services/{id}/form-schema/versions` | `arki.services.service.read` | live — newest first |
| GET | `/services/{id}/price-items` | `arki.services.service.read` | live — all items, `is_current` flag |
| POST | `/services/{id}/price-items` | `arki.services.price-list.update` | live — 201 |
| PUT | `/services/{id}/price-items/{price_id}` | `arki.services.price-list.update` | live |
| DELETE | `/services/{id}/price-items/{price_id}` | `arki.services.price-list.update` | live — 204; switches it off, kept for history |

**ServiceCreate** (POST `/services`):

```json
{
  "code": "tank-cleaning",
  "category": "cleaning",
  "name": {"en": "Water tank cleaning", "am": "..."},
  "short_name": {"en": "Tank cleaning"},
  "summary": {"en": "One paragraph"},
  "provides": [{"en": "Mechanical cleaning"}],
  "benefits": [{"en": "Safe water"}],
  "is_recurring": true,
  "default_interval_days": 180,
  "display_order": 1
}
```

`code`: kebab-case `^[a-z0-9]+(-[a-z0-9]+)*$`, 2–50 chars. `category`: `cleaning`, `water-quality`, `consultancy`,
`facility-management`, `other`. `default_interval_days` is required when `is_recurring` is true.
In `PUT`, `null` clears only `summary` and `default_interval_days`; for other fields it means "no change".

**ServiceOut** = the fields above plus `id`, `is_active`, `form_version` (current form version or `null`),
`created_at`, `updated_at`.

**FormSchemaOut**: `{version, is_current, schema: {fields: [...]}, created_by, created_at}`.

**PriceItemCreate**: `{name: {en, am?}, unit, unit_price: "2500.00", vat_rate: "15.00" (default), valid_from: "2026-12-03", valid_to: null, display_order}`.
`unit`: `tank`, `m3`, `sample`, `visit`, `hour`, `day`, `site`, `item`, `km`. `valid_to` must not be before `valid_from`.

**PriceItemOut** = those fields plus `id`, `service_id`, `is_active`, `price_with_vat`, `is_current`.

**PublicServiceOut** (website): `{code, category, name, short_name, summary, provides, benefits, is_recurring,
default_interval_days, form_version, form: {fields} | null, prices: [{name, unit, unit_price, vat_rate, price_with_vat}]}`.

## Customers

Details and rules: [customers.md](customers.md). Phones may be sent in any common format and come back as `+251...`.

| Method | Path | Permission | Status |
| --- | --- | --- | --- |
| GET | `/customers?q=&type=&status=&region=&city=&page=&page_size=` | `arki.customers.customer.read` | live — `Page[CustomerOut]`, newest first; `q` searches name, code, phone, email, TIN |
| POST | `/customers` | `arki.customers.customer.create` | live — 201; `CUSTOMER_DUPLICATE` (409) unless `allow_duplicate` |
| POST | `/customers/check-duplicates` | `arki.customers.customer.read` | live — `{name?, phone?, email?, tin?}` → `[{customer, reasons[]}]` |
| GET | `/customers/duplicates` | `arki.customers.customer.merge` | live — `[{match_on, value, customers[]}]` |
| POST | `/customers/merge` | `arki.customers.customer.merge` | live — `{source_id, target_id}` → `{target, moved_contacts, moved_sites}` |
| GET | `/customers/export?(list filters)` | `arki.customers.customer.export` | live — CSV file download |
| POST | `/customers/import?dry_run=true` | `arki.customers.customer.create` | live — multipart `file` (CSV) → `{dry_run, created, skipped_duplicates, errors[{row, message}]}` |
| GET | `/customers/{id}` | `arki.customers.customer.read` | live |
| PUT | `/customers/{id}` | `arki.customers.customer.update` | live — send only changed fields |
| GET | `/customers/{id}/contacts` | `arki.customers.customer.read` | live — primary first |
| POST | `/customers/{id}/contacts` | `arki.customers.customer.update` | live — 201 |
| PUT/DELETE | `/customers/{id}/contacts/{contact_id}` | `arki.customers.customer.update` | live — DELETE 204 (soft delete) |
| GET | `/customers/{id}/sites` | `arki.customers.customer.read` | live |
| POST | `/customers/{id}/sites` | `arki.customers.customer.update` | live — 201 |
| GET/PUT | `/sites/{site_id}` | read / `arki.customers.customer.update` | live |
| GET | `/sites/{site_id}/assets` | `arki.customers.customer.read` | live |
| POST | `/sites/{site_id}/assets` | `arki.customers.asset.update` | live — 201 |
| PUT | `/sites/{site_id}/assets/{asset_id}` | `arki.customers.asset.update` | live |
| GET | `/customers/{id}/history?fiscal_year_id=` | `arki.customers.customer.read` | planned (step 6) |

**CustomerCreate**:

```json
{
  "type": "business",
  "name": "Bole Heights Condominium",
  "phone": "0911 22 33 44",
  "email": "facility@boleheights.et",
  "tin": "0012345678",
  "region": "Addis Ababa", "city": "Addis Ababa", "subcity": "Bole", "woreda": "03", "kebele": null,
  "address_line": "Near Edna Mall",
  "preferred_channel": "sms",
  "language": "en",
  "status": "active",
  "source": "staff",
  "account_manager_id": null,
  "notes": null,
  "allow_duplicate": false
}
```

`type`: `individual`, `business`, `government`, `ngo`. `status`: `lead`, `active`, `inactive`. `source`: `staff`,
`web`, `ai`, `import`, `referral`. `preferred_channel`: `sms`, `email` (needs `email`), `phone`. `tin`: 10 digits.

**CustomerOut** = those fields (normalised) plus `id`, `code`, `user_id`, `created_at`, `updated_at`.

**ContactCreate**: `{name, role?, phone?, email?, is_primary}` (phone or email required).
**SiteCreate**: `{name, region?, city?, subcity?, woreda?, kebele?, address_line?, landmark?, latitude?, longitude?}`
(coordinates both or neither). **SiteOut** adds `id`, `customer_id`, `is_active`.
**AssetCreate**: `{asset_type, name, capacity_m3?, material?, installed_on?, attributes: {}}`. `asset_type`:
`overhead_tank`, `underground_tank`, `reservoir`, `water_well`, `borehole`, `pipeline`, `treatment_unit`, `other`.
**AssetOut** adds `id`, `site_id`, `is_active`.

## Service requests and field jobs

Rules, the status table and the booking flow: [requests.md](requests.md). `*_name` fields are "First Last" of a
staff user, or null.

- `RequestListItem` = `{id, number, status, priority, channel, created_at, requested_date, scheduled_date, customer: {id, code, name, phone}, service: {id, code, short_name: {en, am?}}, assigned: {id, name} | null}`
- `RequestOut` = `{id, number, status, priority, channel, created_at, updated_at, requested_date, scheduled_date, completed_at, cancel_reason, notes, contact_name, contact_phone, contact_email, answers, form_version, form: {fields: [...]} | null (the form version the request used), customer: {id, code, name, phone, email, status}, site: {id, name, city, subcity, woreda, address_line, landmark} | null, service: {id, code, name, short_name}, assigned: {id, name} | null, created_by_name}`
- `TimelineEvent` = `{id, kind (created/status/assigned/note/updated), from_status, to_status, note, data, actor_id, actor_name, at}`
- `status`: `new`, `scheduled`, `completed`, `cancelled` · `priority`: `normal`, `urgent` · `channel`: `web`, `staff`, `phone`

| Method | Path | Permission | Status |
| --- | --- | --- | --- |
| POST | `/public/service-requests` | public (creates lead customer) | **live** — `{service_code, name (1-200), phone, email?, answers: {}, language?: en\|am, website? (honeypot)}` → `202 {number, status:"new"}`. Finds the customer by phone or creates a `lead` (source `web`). A filled honeypot gets a normal-looking answer and nothing is saved. Errors: `TOO_MANY_REQUESTS` 429 (5 per IP per 10 minutes), `NOT_FOUND` 404 (unknown or switched-off service), `VALIDATION_ERROR` 422 (field `phone`), `FORM_INVALID` 422 (`details.errors[] = {field, message}`; field `_form` when answers are sent for a service without a form) |
| GET | `/service-requests?q=&status=&service_id=&customer_id=&assigned_to=&mine=&fiscal_year_id=&page=&page_size=` | `arki.requests.service-request.read` | **live** — `Page[RequestListItem]`, newest first. `q` searches number, customer name and code, contact and customer phone. `mine=true` = assigned to me; `assigned_to=none` = unassigned |
| GET | `/service-requests/counts?mine=` | `arki.requests.service-request.read` | **live** — `{new, scheduled, completed, cancelled}` |
| GET | `/service-requests/assignees` | `arki.requests.service-request.assign` | **live** — `[{id, name}]` active staff users by name, for the "Assign to" picker |
| POST | `/service-requests` | `arki.requests.service-request.create` | **live** — `{customer_id, site_id?, service_id, answers: {}, priority: normal, channel: staff\|phone, requested_date?, notes? (≤5000), assigned_to?}` → `201 RequestOut`. `assigned_to` also needs `.assign` (else 403). Errors: `NOT_FOUND` 404 (customer, service), `SERVICE_INACTIVE` 409, `VALIDATION_ERROR` 422 (`site_id` not the customer's, `assigned_to` not an active staff user), `FORM_INVALID` 422 |
| GET | `/service-requests/{id}` | `arki.requests.service-request.read` | **live** — `RequestOut` |
| PUT | `/service-requests/{id}` | `arki.requests.service-request.update` | **live** — any of `{site_id, priority, requested_date, notes, answers}` → `RequestOut`; answers checked against the request's own form version; timeline event `updated` with `data.fields`. Errors: `REQUEST_CLOSED` 409 (completed or cancelled), `VALIDATION_ERROR` 422 (`site_id`), `FORM_INVALID` 422 |
| POST | `/service-requests/{id}/status` | `arki.requests.service-request.update` | **live** — `{status, note? (≤2000), scheduled_date?}` → `RequestOut`. Errors: `INVALID_STATUS_CHANGE` 409 (`details.from`, `to`, `allowed[]`), `VALIDATION_ERROR` 422 (`scheduled_date` when scheduling, `note` when cancelling) |
| POST | `/service-requests/{id}/assign` | `arki.requests.service-request.assign` | **live** — `{user_id: uuid \| null}` → `RequestOut`; null unassigns. Error: `VALIDATION_ERROR` 422 (`user_id` not an active staff user) |
| POST | `/service-requests/{id}/notes` | `arki.requests.service-request.update` | **live** — `{note (1-2000)}` → `201 TimelineEvent` |
| GET | `/service-requests/{id}/timeline` | `arki.requests.service-request.read` | **live** — `[TimelineEvent]`, oldest first |
| GET/POST | `/service-requests/{id}/attachments` | `arki.requests.service-request.update` | planned |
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

Rules: [cms.md](cms.md). Section keys: `site`, `hero`, `services`, `about`, `advantages`, `process`, `gallery`,
`contact`, `footer` (unknown key → `NOT_FOUND` 404). `*_name` fields are "First Last" of a staff user, or null.

- `SectionOut` = `{key, draft, published|null, version, has_draft_changes, published_at|null, published_by_name|null, updated_at, updated_by_name|null}`
- `MediaOut` = `{id, url, original_name, content_type, size, alt|null, created_at}`; `url` is `/media/<file_name>`
- `MessageOut` = `{id, name, email, phone|null, subject|null, message, status, created_at, read_at|null, read_by_name|null}`

| Method | Path | Permission | Status |
| --- | --- | --- | --- |
| GET | `/public/site-content` | public | **live** — `{"sections": {key: published content}}`, only published sections. `Cache-Control: public, max-age=60` |
| POST | `/public/contact` | public | **live** — body `{name, email, phone?, subject?, message, website?}` (same fields as the website form; `website` is a hidden honeypot) → `202 {"status":"received"}`, stored in the contact inbox. Error: `TOO_MANY_MESSAGES` 429 (5 per IP per 10 minutes) |
| GET | `/media/{file_name}` (no `/api/v1` prefix) | public | **live** — uploaded image files |
| GET | `/cms/sections` | `arki.cms.page.update` | **live** — `[SectionOut]`, saved sections only |
| GET | `/cms/sections/{key}` | `arki.cms.page.update` | **live** — `SectionOut`; 404 if never saved |
| PUT | `/cms/sections/{key}` | `arki.cms.page.update` | **live** — `{"content": {...}}` → `SectionOut` (draft saved). Error: `VALIDATION_ERROR` 422, fields like `content.items.0.title` |
| POST | `/cms/sections/{key}/publish` | `arki.cms.content.publish` | **live** — → `SectionOut` (version + 1). Errors: `NOT_FOUND` 404, `NOTHING_TO_PUBLISH` 409 |
| POST | `/cms/sections/{key}/discard` | `arki.cms.page.update` | **live** — → `204`; draft = published, or the section is removed if never published |
| GET | `/cms/sections/{key}/versions` | `arki.cms.page.update` | **live** — `[{version, content, published_at, published_by_name}]`, newest first, max 30 |
| POST | `/cms/sections/{key}/versions/{version}/restore` | `arki.cms.page.update` | **live** — draft = that version → `SectionOut`; 404 if the version does not exist |
| GET | `/cms/preview` | `arki.cms.page.update` | **live** — `{"sections": {key: draft}}` for every saved section |
| GET | `/cms/media` | `arki.cms.page.update` | **live** — paged `MediaOut`, newest first |
| POST | `/cms/media` | `arki.cms.page.update` | **live** — multipart `file` + optional `alt` → `201 MediaOut`. Errors: `MEDIA_TOO_LARGE` 413, `MEDIA_TYPE` 422 |
| PUT | `/cms/media/{id}` | `arki.cms.page.update` | **live** — `{alt}` → `MediaOut` |
| DELETE | `/cms/media/{id}` | `arki.cms.page.update` | **live** — → `204`. Error: `MEDIA_IN_USE` 409 (`details.sections`) |
| GET | `/cms/messages` | `arki.cms.message.read` | **live** — paged `MessageOut`, newest first. Filters: `status` (new, read, archived), `q` (name, email, subject, message) |
| GET | `/cms/messages/counts` | `arki.cms.message.read` | **live** — `{new, read, archived}` |
| GET | `/cms/messages/{id}` | `arki.cms.message.read` | **live** — `MessageOut` |
| PUT | `/cms/messages/{id}` | `arki.cms.message.update` | **live** — `{status}` → `MessageOut`; the first move to read / archived sets `read_at`, `read_by` |
| DELETE | `/cms/messages/{id}` | `arki.cms.message.update` | **live** — soft delete → `204` |
| GET | `/public/pages/{slug}`, `/public/menus`, `/public/settings` | public | planned |
| GET/POST/PUT | `/cms/pages`, `/cms/pages/{id}` | `arki.cms.page.update` | planned |
| GET | `/cms/pages/{id}/versions` | `arki.cms.page.update` | planned |
| POST | `/cms/pages/{id}/publish` | `arki.cms.content.publish` | planned |
| CRUD | `/cms/menus` | `arki.cms.menu.update` | planned |
| CRUD | `/cms/posts`, `/cms/faqs`, `/cms/testimonials`, `/cms/partners`, `/cms/team` | `arki.cms.page.update` | planned |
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

## Errors

Every error body is `{"code": "...", "message": "...", "details": {...}}`.

| HTTP | Code | When |
| --- | --- | --- |
| 400 | `INVALID_PASSWORD` | The current password is wrong when changing password |
| 401 | `NOT_AUTHENTICATED` | Access token missing, invalid or expired; session ended; or user inactive |
| 401 | `INVALID_CREDENTIALS` | Wrong login or password (unknown users get the same response) |
| 401 | `SESSION_EXPIRED` | Refresh failed: unknown or reused token, or a session that is revoked, expired or idle |
| 403 | `PERMISSION_DENIED` | Missing permission; `details.permission` names it |
| 403 | `ACCOUNT_INACTIVE` | Correct password, but the account is deactivated |
| 403 | `PRIVILEGE_ESCALATION` | Granting permissions you do not hold; `details.permissions` lists them |
| 404 | `NOT_FOUND` | The record does not exist or is deleted; `details.entity` |
| 404 | `ROLE_NOT_FOUND` | One of `role_ids` does not exist; `details.role_ids` |
| 409 | `USER_EXISTS` | The email or phone is already used |
| 409 | `ROLE_EXISTS` | The role name is already used (case-insensitive) |
| 409 | `ROLE_IN_USE` | Deleting a role that users still hold |
| 409 | `SYSTEM_ROLE` | Renaming, deleting or editing a system role (Super Admin) |
| 409 | `LAST_SUPER_ADMIN` | The change would leave no active Super Admin |
| 409 | `CANNOT_CHANGE_SELF` | Deactivating or deleting your own account |
| 409 | `CUSTOMER_DUPLICATE` | Phone, email or TIN already belongs to another customer; `details.matches[] = {customer, reasons}` |
| 409 | `MERGE_BOTH_HAVE_LOGINS` | Merging two customers that each have a portal login |
| 409 | `SERVICE_CODE_EXISTS` | A service with this `code` already exists |
| 409 | `NOTHING_TO_PUBLISH` | Publishing a CMS section whose draft is already published |
| 409 | `MEDIA_IN_USE` | Deleting an image that a section's draft or published content uses; `details.sections` |
| 409 | `SERVICE_INACTIVE` | Creating a service request for a switched-off service |
| 409 | `INVALID_STATUS_CHANGE` | A status move the rules do not allow; `details.from`, `details.to`, `details.allowed[]` |
| 409 | `REQUEST_CLOSED` | Editing a completed or cancelled service request |
| 422 | `VALIDATION_ERROR` | Invalid request body or query; `details.errors[] = {field, message, type}` |
| 422 | `PASSWORD_POLICY` | Weak password; `details.rules[]` lists the rules broken |
| 422 | `PASSWORD_REUSED` | The password is one of the last 5 used |
| 413 | `IMPORT_TOO_LARGE` | CSV larger than 2 MB or more than 5,000 rows |
| 413 | `MEDIA_TOO_LARGE` | Uploaded image larger than `MEDIA_MAX_BYTES` (5 MB); `details.max_bytes` |
| 422 | `MEDIA_TYPE` | Uploaded file is not a PNG, JPEG or WebP image (checked by its first bytes) |
| 422 | `IMPORT_INVALID_FILE` | CSV is not UTF-8 or its header is wrong; `details.missing`, `details.unknown`, `details.allowed` |
| 422 | `MERGE_SAME_CUSTOMER` | `source_id` equals `target_id` |
| 422 | `FORM_INVALID` | Booking-form answers are wrong; `details.errors[] = {field, message}` (all problems at once) |
| 422 | `UNKNOWN_PERMISSION` | Unknown or deprecated permission keys; `details.permissions` |
| 423 | `ACCOUNT_LOCKED` | Locked after 5 failed attempts; `details.locked_until` |
| 429 | `TOO_MANY_MESSAGES` | More than 5 contact-form messages from one IP in 10 minutes |
| 429 | `TOO_MANY_REQUESTS` | More than 5 website bookings (`/public/service-requests`) from one IP in 10 minutes |
| 429 | `RATE_LIMITED` | Planned |

## Permission catalogue

The full list is `app/modules/identity/permissions-seed.json`. Actions used: `create`, `read`, `update`, `delete`,
`approve`, `assign`, `merge`, `export`, `execute`, `publish`, `close`.
