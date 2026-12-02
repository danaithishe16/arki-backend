# Database — PostgreSQL 16 (+ pgvector)

One database, one schema per module. Every table uses `EntityMixin`: UUID `id`, `created_at/by`,
`updated_at/by`, soft delete `deleted_at`. Changes only through Alembic migrations.
Update this file in the same change as any new or altered table.

| Schema | Table | Key columns |
| --- | --- | --- |
| identity | users | first_name, last_name, email, phone, user_type (staff/customer), avatar_url, language, is_active |
| identity | user_auth | user_id, password_hash, email_confirmed, phone_confirmed, mfa_enabled, lockout_end, access_failed_count, last_login_at, last_password_change_at |
| identity | roles | name, description, redirect_url, is_system, is_default |
| identity | permissions | key, module, resource, action, allowed_client_types, is_allowed_for_owner, is_deprecated |
| identity | role_permissions | role_id, permission_id |
| identity | user_roles | user_id, role_id, expires_at, is_active, is_preferred |
| identity | sessions | user_id, device, client_type, status, expires_at, revoked_at |
| identity | refresh_tokens | session_id, token_hash, expires_at, revoked_at, ip |
| identity | auth_tokens | user_id, purpose (email_verification, password_reset, otp, one_time_login), token_hash, expires_at, consumed_at, failed_attempts, locked_until |
| identity | mfa_methods, password_history, login_history | as in HST identity-service |
| core | fiscal_years | name, start_date, end_date, status (open/closed/archived) |
| core | audit_logs | actor_id, proxied_by, action, entity, entity_id, before (JSONB), after (JSONB), ip, at |
| core | number_sequences | doc_type, fiscal_year_id, prefix, next_value |
| customers | customers | code, type, name, tin, phone, email, region, city, woreda, kebele, geo, preferred_channel, status, source, account_manager_id, user_id |
| customers | customer_contacts | customer_id, name, role, phone, email, is_primary |
| customers | sites | customer_id, name, address, geo |
| customers | assets | site_id, asset_type (tank/well/pipeline/treatment), attributes (JSONB), capacity, material, installed_on |
| services | services | code, name (EN/AM), category, description, is_recurring, default_interval_days, is_active |
| services | service_form_schemas | service_id, version, schema (JSONB), is_current |
| services | price_items | service_id, name, unit, unit_price, vat_rate, valid_from, valid_to |
| requests | service_requests | number, customer_id, site_id, service_id, form_schema_version, answers (JSONB), **status** (new/scheduled/completed/cancelled), priority, fiscal_year_id, channel (web/staff/ai), requested_date, assigned_team_id |
| requests | request_assets | request_id, asset_id |
| requests | request_status_history | request_id, from_status, to_status, actor_id, note, at |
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
| cms | pages, page_versions, sections | slug, locale, title, status, seo (JSONB), published_at · section: page_id, type, order, content (JSONB) |
| cms | menus, menu_items, media, site_settings, posts, testimonials, partners, team_members, faqs, form_submissions | website content; `form_submissions` stores `/public/contact` messages |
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
