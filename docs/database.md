# Database — PostgreSQL 16 (+ pgvector)

One database, one schema per module. Every table uses `EntityMixin`: UUID `id`, `created_at/by`,
`updated_at/by`, soft delete `deleted_at`. Changes only through Alembic migrations.
Update this file in the same change as any new or altered table.

**Live** means the table is created by a migration in `migrations/versions/` (currently `0001_core_and_identity_tables`, `0002_services_tables`, `0003_customers_tables`, `0004_cms_tables`, `0005_requests_tables`). Everything else is the agreed design and does not exist yet.

Tables that are not business entities (permissions, links, tokens, history, audit) use a plain UUID `id` instead of `EntityMixin`. Constraint names follow the naming convention in `app/db/base.py`.

| Schema | Table | Key columns |
| --- | --- | --- |
| identity | users | first_name, last_name, email (lowercase; unique while not deleted), phone (unique while not deleted), user_type (staff/customer), avatar_url, language (en/am), is_active. **Live** |
| identity | user_auth | user_id (PK), password_hash (Argon2id), email_confirmed, phone_confirmed, mfa_enabled, must_change_password, lockout_end, access_failed_count, last_login_at, last_password_change_at. **Live** |
| identity | roles | name (unique while not deleted; the API compares names case-insensitively), description, redirect_url, is_system, is_default. **Live** |
| identity | permissions | key (unique), module, resource, action, description, allowed_client_types (planned), is_allowed_for_owner (planned), is_deprecated. **Live**; filled by `python -m app.cli sync-permissions` |
| identity | role_permissions | role_id + permission_id (composite PK). **Live** |
| identity | user_roles | user_id, role_id (unique pair), expires_at, is_active, is_preferred, assigned_by, assigned_at. **Live** |
| identity | sessions | user_id, device, ip, client_type, status (active/revoked/expired), remember, created_at, last_seen_at, expires_at, revoked_at, revoke_reason. **Live** |
| identity | refresh_tokens | session_id, token_hash (SHA-256, unique), expires_at, revoked_at, replaced_by_id, ip. **Live** |
| identity | login_history | user_id (nullable), login (as typed), success, reason (success/invalid_credentials/locked/inactive), ip, user_agent, client_type, at. **Live** |
| identity | password_history | user_id, password_hash, created_at. **Live** |
| identity | auth_tokens | user_id, purpose (email_verification, password_reset, otp, one_time_login), token_hash, expires_at, consumed_at, failed_attempts, locked_until. Planned |
| identity | mfa_methods | user_id, type (totp/sms), secret (encrypted), confirmed_at. Planned |
| core | fiscal_years | name (FY2026/27, unique), start_date, end_date, status (open/closed/archived). **Live**; created on first use by `app.core.fiscal.get_or_create_fiscal_year` |
| core | audit_logs | actor_id, proxied_by, action, entity, entity_id, before (JSONB), after (JSONB), ip, at; indexes (entity, entity_id) and at. **Live**; written by `app.core.audit.record_audit` |
| core | number_sequences | doc_type + fiscal_year_id (unique), prefix, next_value. **Live**; `app.core.fiscal.next_number` gives `REQ-2026-00001`, row-locked, restarting each fiscal year |
| customers | customers | code (CUS-2026-00001, unique), type (individual/business/government/ngo), name, tin (10 digits), phone (E.164 `+251...`, required), email (lowercase), region, city, subcity, woreda, kebele, address_line, preferred_channel (sms/email/phone), language (en/am), status (lead/active/inactive), source (staff/web/ai/import/referral), account_manager_id, user_id (portal login, later), notes, merged_into_id; indexes on phone, email, tin. **Live**; see [customers.md](customers.md) |
| customers | customer_contacts | customer_id, name, role, phone, email, is_primary (one per customer). **Live** |
| customers | sites | customer_id, name, region, city, subcity, woreda, kebele, address_line, landmark, latitude, longitude (NUMERIC 9,6), is_active. **Live** |
| customers | assets | site_id, asset_type (overhead_tank/underground_tank/reservoir/water_well/borehole/pipeline/treatment_unit/other), name, capacity_m3, material, installed_on, attributes (JSONB), is_active. **Live** |
| services | services | code (unique, permanent), category, name / short_name / summary (JSONB `{en, am}`), provides, benefits (JSONB lists), is_recurring, default_interval_days, display_order, is_active. **Live**; see [services.md](services.md) |
| services | service_form_schemas | service_id, version (unique per service), schema (JSONB `{fields: [...]}`), is_current (one per service: partial unique index), created_by, created_at. Plain UUID id, never edited. **Live** |
| services | price_items | service_id, name (JSONB), unit, unit_price NUMERIC(14,2) ETB, vat_rate NUMERIC(5,2) default 15.00, valid_from, valid_to, display_order, is_active. **Live** |
| requests | service_requests | **live** · number (REQ-2026-00001, unique), fiscal_year_id (FK core.fiscal_years, from the creation date), customer_id (FK customers.customers), site_id (FK customers.sites, nullable, must be the customer's), service_id (FK services.services), form_version (null = no form), answers (JSONB), **status** (new/scheduled/completed/cancelled), priority (normal/urgent), channel (web/staff/phone), requested_date, scheduled_date, assigned_to (FK identity.users, nullable), contact_name, contact_phone, contact_email (as typed in a web booking), notes (internal), cancel_reason, completed_at, ip (web bookings, for the rate limit); indexes status, customer_id, service_id, assigned_to, created_at, (ip, created_at). See [requests.md](requests.md) |
| requests | request_events | **live** · request_id (FK, cascade), kind (created/status/assigned/note/updated), from_status, to_status, note, data (JSONB, e.g. `{"scheduled_date"}`, `{"user_id", "name"}`, `{"fields": [...]}`), actor_id (FK identity.users; null for website bookings), at; index (request_id, at). Plain UUID id; append-only (the timeline) |
| requests | request_assets | request_id, asset_id. Planned |
| requests | assigned_team_id on service_requests | Planned with teams (today a request is assigned to one staff user) |
| requests | jobs | request_id, team_id, scheduled_start, scheduled_end, check_in_at/geo, check_out_at, status, checklist (JSONB), signature_url |
| requests | teams, team_members | team: name, vehicle · member: team_id, user_id, role |
| requests | attachments | owner_type, owner_id, file_key, kind (before/after/doc), uploaded_by |
| requests | recurrence_plans | asset_id, service_id, interval_days, next_due_date |
| lab | parameters | name, unit, min, max, standard (WHO / ES 261) |
| lab | samples | request_id, code, source, collected_at, collected_by |
| lab | test_results | sample_id, parameter_id, value, unit, pass |
| lab | certificates | request_id, number, type, issued_at, approved_by, qr_token, pdf_key, valid_until |
| finance | quotations, quotation_lines | number, request_id, fiscal_year_id, status, total, vat, valid_until |
| finance | invoices, invoice_lines | number, customer_id, fiscal_year_id, status, total, due_date |
| finance | payments | invoice_id, method, reference, amount, paid_at |
| cms | site_sections | **live** · key (unique: site, hero, services, about, advantages, process, gallery, contact, footer), draft (JSONB), published (JSONB, null = never published), version (number of publishes, 0 = never), published_at, published_by |
| cms | section_versions | **live** · section_key + version (unique together), content (JSONB), published_at, published_by — one row per publish |
| cms | media | **live** · file_name (unique: uuid hex + extension; the file is in `MEDIA_DIR`), original_name, content_type (png / jpeg / webp), size (bytes), alt |
| cms | form_submissions | **live** · name, email, phone, subject, message, status (new / read / archived), ip, read_at, read_by; indexes (status) and (ip, created_at) — `/public/contact` messages |
| cms | pages, page_versions, menus, menu_items, site_settings, posts, testimonials, partners, team_members, faqs | planned website content |
| notify | providers | channel, provider, credentials (encrypted, key_version), sender, base_url, callback_url, max_retries, is_primary, is_active |
| notify | events | key, module, description, placeholders |
| notify | templates | key, channel, locale, version, subject, body, placeholders, is_default, is_active |
| notify | rules | service_id (nullable = all), event_key, channels, template_id, recipients (JSONB), timing (JSONB), quiet_hours, priority, is_active |
| notify | preferences | user_id/customer_id, category, channel, enabled, language |
| notify | notification_log | idempotency_key, event, rule_id, channel, recipient, subject, body, status, attempts, provider_message_id, error, cost, sent_at |
| notify | outbox | event_key, payload (JSONB), created_at, processed_at |
| ai | conversations, messages, tool_calls | user_id or visitor_id, mode, tokens, cost, rating |
| ai | kb_documents | title, visibility (public/customer/staff), source |
| ai | kb_chunks | document_id, text, embedding (vector) |
| feedback | feedback, complaints | request_id, rating, comment · complaint: status, sla_due, resolution |

## Rules

- `fiscal_year_id` is set from the business date on insert and indexed on every request and finance table.
- Dynamic form answers are validated against the schema version saved on the request.
- GIN indexes on filtered JSONB columns; trigram index on customer name; PostGIS optional for maps.
- Encrypt national ID numbers and provider credentials at column level.
- Unique: customer phone, customer email, business TIN, permission key, role name.
- Soft-deleted rows keep their data. The unique indexes on `users.email`, `users.phone` and `roles.name` are partial (`WHERE deleted_at IS NULL`), so a deleted user's email can be reused.
- Only hashes are stored for passwords (Argon2id) and refresh tokens (SHA-256).
