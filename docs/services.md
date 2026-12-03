# Services — catalogue, booking forms, prices

Module: `app/modules/services`. Tables: `services.services`, `services.service_form_schemas`,
`services.price_items` (migration `0002_services_tables`). Endpoints: [api.md](api.md) ("Services").

A **service** is something Arki sells (tank cleaning, water testing, ...). Each service has:

1. **Catalogue text** shown on the website: name, short name, summary, "What we provide", "Key benefits".
2. A **booking form** the customer fills in: a JSON list of fields, kept in versions.
3. **Price items**: price lines with a unit, VAT and the dates they apply.

Adding a service, changing its form or its prices needs no code change and no deploy.

## 1. Rules

| Rule | Why |
| --- | --- |
| `code` (e.g. `water-quality`) is set once and never changes | The website links to `/services/<code>` |
| Services are **deactivated**, never deleted | Requests and invoices point at them |
| Saving a form adds **version n+1** and makes it current; old versions are never edited | A request stores the version it was filled with, so old answers always match their form |
| Only one version per service is current | Enforced by the partial unique index `uq_service_form_schemas_current` |
| Price items are **deactivated**, never deleted (`DELETE` switches them off) | Quotations and invoices copy price lines |
| Money is NUMERIC(14,2) in Ethiopian Birr, sent as a **string** (`"2500.00"`) | No floating-point rounding errors |
| A price is **current** when active and today (Addis Ababa date) is between `valid_from` and `valid_to` (empty `valid_to` = no end) | Price changes can be scheduled in advance |
| `price_with_vat = unit_price × (1 + vat_rate / 100)`, rounded half-up to the cent; VAT defaults to 15% | Ethiopian VAT |
| Every change is written to `core.audit_logs` (`service.create`, `service.update`, `service.activate`, `service.deactivate`, `service.form_schema.save`, `service.price.create/update/deactivate`, `service.seed`) | Who changed what, when |

## 2. Localized text

Every text a customer sees is `{"en": "...", "am": "..."}`. `en` is required, `am` (Amharic) optional and
may be `null`. The frontend shows `am` when the visitor chose Amharic and it exists, otherwise `en`.

## 3. Booking-form format

```json
{
  "fields": [
    {
      "key": "asset_type",
      "type": "select",
      "label": {"en": "What needs cleaning?", "am": "ምን ይጸዳ?"},
      "help": {"en": "Choose the main item"},
      "required": true,
      "options": [
        {"value": "overhead_tank", "label": {"en": "Overhead tank"}},
        {"value": "reservoir", "label": {"en": "Reservoir"}}
      ]
    },
    {"key": "tank_count", "type": "number", "label": {"en": "How many tanks?"}, "required": true, "min": 1, "max": 100}
  ]
}
```

| Property | Meaning |
| --- | --- |
| `key` | snake_case, starts with a letter, max 50 chars (`^[a-z][a-z0-9_]{0,49}$`). The key in the answers JSON. Unique in the form |
| `type` | `text`, `textarea`, `number`, `select`, `multiselect`, `checkbox`, `date`, `phone`, `email` |
| `label`, `help` | Localized text. `help` is optional, shown under the field |
| `required` | Default `false` |
| `min`, `max` | `number`: smallest/largest value. `text`/`textarea`: shortest/longest length. `multiselect`: fewest/most choices |
| `options` | Only for `select`/`multiselect` (required there): `{value, label}`; `value` is `^[a-z0-9][a-z0-9_-]{0,49}$`, unique |

A form has 1–50 fields. Invalid forms are rejected with `422 VALIDATION_ERROR`.

### Answer rules (checked by `forms.validate_answers`)

The answers object is `{"<key>": value}`. The backend checks every answer, collects **all** problems, and
returns `422 FORM_INVALID` with `details.errors = [{"field": "<key>", "message": "..."}]`.

| Type | Value | Checks |
| --- | --- | --- |
| `text` | string | length `min`..`max` (default max 200), measured after trimming |
| `textarea` | string | length `min`..`max` (default max 5000) |
| `number` | JSON number (not `true`/`false`) | `min` ≤ value ≤ `max` |
| `select` | string | one of the option values |
| `multiselect` | list of strings | each an option value, no repeats, count `min`..`max` |
| `checkbox` | `true` / `false` | a **required** checkbox must be `true` (e.g. "I agree") |
| `date` | `"YYYY-MM-DD"` | a real calendar date |
| `phone` | string | `+` optional, then 9–15 digits (`+251911223344`) |
| `email` | string | looks like an email address |

- Unknown keys → `"Unknown field"`.
- Empty values (`null`, `""`, spaces only, `[]`) count as "not answered": `"Required"` if required, else dropped.
- The returned (stored) answers have text trimmed and unanswered optional fields removed.
- Used by service requests in build step 6; the form version is stored with each request.

## 4. Starting catalogue (seed)

`app/modules/services/services-seed.json` holds the four services shown on the website today, with their
English text copied from the website and a first booking form each:

| Code | Category | Recurring |
| --- | --- | --- |
| `cleaning-disinfection` | cleaning | every 180 days |
| `water-quality` | water-quality | no |
| `consultancy` | consultancy | no |
| `facility-management` | facility-management | every 30 days |

```bash
python -m app.cli seed-services
```

It adds only services whose `code` does not exist yet, so it is safe to run again and never overwrites
admin edits. **Prices are not seeded**: enter real prices in the admin (or with `POST /services/{id}/price-items`).
Amharic text is empty until someone adds it.

## 5. Permissions

| Key | Allows |
| --- | --- |
| `arki.services.service.read` | List and view services, forms, versions and price items (admin) |
| `arki.services.service.create` | Create a service |
| `arki.services.service.update` | Edit, activate, deactivate a service |
| `arki.services.form-schema.update` | Save a new booking-form version |
| `arki.services.price-list.update` | Add, edit, deactivate price items |

`/public/services` needs no login and shows only active services, the current form and today's prices,
without internal ids.

## 6. Frontend checklist

- Website service pages: `GET /api/v1/public/services` (or `/public/services/{code}`) instead of the
  hard-coded `SERVICES` list in `components/arki-site.tsx`. Same fields: `name` = title, `short_name` = short,
  `summary` = subtitle, `provides`, `benefits`. Icons stay in the frontend, keyed by `code`.
- Booking form: render `form.fields` by `type`; send answers as `{key: value}` with
  `form_version` (step 6). Show `details.errors[].message` under the field whose `key` matches.
- Prices: show `price_with_vat` (string; format it, do not do math with floats).
- Admin screens (later): services list/edit, form builder (saves via `PUT /services/{id}/form-schema`),
  version history, price list.
