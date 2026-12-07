# Service requests — status, assignment, timeline, website booking

Module: `app/modules/requests`. Tables: `requests.service_requests`, `requests.request_events` (migration
`0005_requests_tables`). Endpoints: [api.md](api.md) ("Service requests and field jobs").
Permissions: `arki.requests.service-request.read / create / update / assign`.

```
Website form ──POST /public/service-requests──▶ customer found by phone, or new lead ──▶ request (new)
Staff        ──POST /service-requests─────────▶ request (new)
                 /status: new ⇄ scheduled ──▶ completed        any open request ──▶ cancelled ──▶ new
                 /assign, /notes, PUT ─────▶ request_events (the timeline)  +  core.audit_logs
```

## 1. Status

A request has one `status` field (CLAUDE.md rule 2: no workflow engine, no stage tables).

| From \ to | new | scheduled | completed | cancelled |
| --- | --- | --- | --- | --- |
| **new** | – | yes, needs `scheduled_date` | no | yes, needs `note` |
| **scheduled** | yes (unschedule; clears `scheduled_date`) | yes (reschedule to a new date) | yes (sets `completed_at`) | yes, needs `note` |
| **completed** | no | no | no | no |
| **cancelled** | yes (reopen; clears `cancel_reason` and `scheduled_date`) | no | no | no |

- Any other move is `409 INVALID_STATUS_CHANGE` with `details = {from, to, allowed: [...]}`; from `completed` the
  message is "A completed request cannot change status".
- Cancelling needs a non-empty `note`; it is stored as `cancel_reason` too. Other moves take an optional note.
- Every move writes a timeline event (kind `status`, `from_status`, `to_status`, `note`; `data.scheduled_date` and
  `data.previous_scheduled_date` when (re)scheduling) and an audit row `service_request.status`.
- Completed and cancelled requests cannot be edited with `PUT` (`409 REQUEST_CLOSED`). Notes can still be added.

## 2. Numbers and fiscal year

`number` comes from `next_number(db, "service_request", "REQ", today_local())`: `REQ-2026-00001`, where 2026 is the
year the fiscal year starts (8 July); numbering restarts every fiscal year. `fiscal_year_id` is set from the same
date. Neither ever changes.

## 3. Answers and form versions

- A request stores the answers to the service's booking form ([services.md](services.md)) and the `form_version`
  they were checked against. `GET /service-requests/{id}` returns that form version as `form`, so labels and
  options can be shown even after the form changes.
- New requests are checked against the service's **current** form; `PUT` re-checks answers against the request's
  **own** version. Errors: `422 FORM_INVALID`, `details.errors[] = {field, message}`.
- A service without a form takes no answers (`{}`); anything else is `FORM_INVALID` on field `_form`, and
  `form_version` is null.
- If the answers contain `preferred_date` (ISO date) and no `requested_date` is given, it becomes `requested_date`.

## 4. Website booking (`POST /public/service-requests`, no login)

1. **Honeypot**: the hidden `website` field must be empty. When a bot fills it, the answer is a normal-looking
   `202 {number, status}` but nothing is saved (same idea as `/public/contact`).
2. **Rate limit**: at most 5 web bookings per IP in 10 minutes (counted from `service_requests.ip`), else
   `429 TOO_MANY_REQUESTS`.
3. **Phone** is normalised to `+251...` (`app/core/phone.py`); invalid → `422 VALIDATION_ERROR` on field `phone`.
4. **Service** must exist and be active (switched-off services are `404`, as on the public catalogue).
5. **Customer**: the first live customer with the same normalised phone is used. Otherwise a new customer is
   created with `status: lead`, `source: web`, `type: individual`, the typed name, phone, email and language,
   numbered and audited like any customer (`customer.create`, no actor). There is no duplicate question here;
   staff merge duplicates later ([customers.md](customers.md)).
6. The request is saved with `channel: web`, the typed `contact_name / contact_phone / contact_email`, the IP, a
   `created` event with no actor and an audit row `service_request.web_create` — all in one transaction.

## 5. Staff work

| Action | Rule |
| --- | --- |
| Create (`.create`) | Service must be active (`409 SERVICE_INACTIVE`); `site_id` must belong to the customer (`422` on `site_id`); `channel` is `staff` or `phone` |
| Assign (`.assign`) | One staff user per request (`assigned_to`), active and `user_type: staff` (`422` on `user_id`); `null` unassigns. Creating with `assigned_to` needs `.assign` too. `GET /service-requests/assignees` lists the people to pick from |
| Edit (`.update`) | `site_id`, `priority`, `requested_date`, `notes`, `answers`; only fields that really changed are recorded (`data.fields`) |
| Notes (`.update`) | Free-text timeline entries (kind `note`), never edited or deleted |
| List (`.read`) | Newest first; `q` (number, customer name / code, phones), `status`, `service_id`, `customer_id`, `assigned_to` (id or `none`), `mine=true`, `fiscal_year_id`; `/counts` per status for the tabs |

Audit rows (`entity: service_request`): `service_request.create`, `.web_create`, `.update`, `.status`, `.assign`,
`.note`, with small before/after snapshots (number, status, priority, dates, assigned_to).

## 6. Planned next

- **Teams** (`teams`, `team_members`) and assigning a request to a team instead of one person.
- **Jobs**: visits with a time window, technician check-in / check-out with location, checklist, photos and
  customer signature; offline field sync (`/field/sync`).
- **Attachments** on requests and jobs (before / after photos, documents) in object storage.
- **Request assets** (which tanks or wells were serviced) and **recurrence plans** (e.g. cleaning every 6 months,
  reminders from `services.default_interval_days`).
- Customer history per fiscal year, moving requests when customers are merged, notifications
  (`request.created`, scheduled, completed) once the notifications module exists.
