# Customers — customers, contacts, sites, assets

Module: `app/modules/customers`. Tables: `customers.customers`, `customers.customer_contacts`,
`customers.sites`, `customers.assets` (migration `0003_customers_tables`). Endpoints: [api.md](api.md) ("Customers").

```
Customer (CUS-2026-00001, Bole Heights Condominium)
├── Contacts   Hana (primary, facility manager), Dawit (accounts)
└── Sites      Block A, Bole  (lat/long, landmark)
    └── Assets Roof tank 1 (overhead_tank, 5 m³), Underground tank (20 m³)
```

Service requests (step 6) will point at a customer, a site and the assets serviced, so history is kept per asset.

## 1. Rules

| Rule | Why |
| --- | --- |
| `code` = `CUS-<fiscal year start>-<5 digits>`, given by the system, never changes | Staff and customers quote it; numbering restarts each Ethiopian fiscal year |
| Phone is required and stored as `+251...` (any common way of typing it is accepted) | The same number typed two ways is recognised as one; SMS needs E.164 |
| Email is stored lowercase; TIN is 10 digits | Exact matching for duplicates |
| A new customer whose phone, email or TIN already exists is refused with `409 CUSTOMER_DUPLICATE` (the matches are in `details.matches`) unless `allow_duplicate: true` | Stops the same customer being created twice |
| Changing a customer's phone/email/TIN to one another customer has is refused (409) | Same reason; merge instead |
| Customers are never deleted: set `status` to `inactive`, or merge | Requests and invoices point at them |
| `status`: `lead` (from the website / AI, not yet confirmed), `active`, `inactive` | |
| `preferred_channel` = `email` needs an email | Notifications (step 7) use this channel |
| One primary contact per customer: setting `is_primary` on one clears the others | Who to call first |
| Contacts need a phone or an email; removing one is a soft delete | |
| Sites and assets are switched off with `is_active: false`, never deleted | History stays attached |
| Site coordinates: both `latitude` and `longitude`, or neither | |
| `null` in a PUT clears only optional fields; for required fields it means "no change" | A form that sends every field cannot wipe a required value |
| Every change is audited (`customer.create/update/merge/export/import`, `customer.contact.*`, `customer.site.*`, `customer.asset.*`) | |

Phone formats accepted (`app/core/phone.py`): `0911223344`, `911223344`, `251911223344`, `+251 91 122 3344`,
`00251911223344`, landlines like `0116623344`; foreign numbers starting with `+` are kept.

## 2. Finding and fixing duplicates

1. **While typing** a new customer, the admin form calls `POST /customers/check-duplicates` with what it has
   (`name`, `phone`, `email`, `tin`) and shows matches with the reason (`phone`, `email`, `tin`, `name`).
   Name matching is "contains" (case-insensitive, at least 3 letters).
2. **On save**, exact phone/email/TIN matches are refused (409) unless staff confirm with `allow_duplicate`.
3. **Clean-up**: `GET /customers/duplicates` lists every phone, email and TIN that two or more customers share.
4. **Merge**: `POST /customers/merge {source_id, target_id}`:
   - moves the source's contacts (as non-primary) and sites (with their assets) to the target;
   - copies fields the target is missing (TIN, email, address fields, account manager, portal login);
   - appends the source's notes to the target's;
   - removes the source (`deleted_at`, `merged_into_id` = target, `status` inactive);
   - refuses if both have different portal logins (`MERGE_BOTH_HAVE_LOGINS`) or they are the same (`MERGE_SAME_CUSTOMER`).
   Later steps will also move the source's requests and invoices.

## 3. CSV export and import

**Export** `GET /customers/export` (same filters as the list) returns a CSV file, UTF-8 with BOM so Excel shows
Amharic correctly. Columns: `code, type, name, phone, email, tin, region, city, subcity, woreda, kebele,
address_line, preferred_channel, language, status, source, created_at`.

**Import** `POST /customers/import` (multipart, field `file`):

- Header row required. Allowed columns: `type, name, phone, email, tin, region, city, subcity, woreda, kebele,
  address_line, preferred_channel, language, notes`. Required: `type`, `name`, `phone`.
- Save from Excel as **CSV UTF-8**. Max 2 MB and 5,000 rows.
- `dry_run=true` (default) only checks; send again with `dry_run=false` to create.
- **All or nothing**: if any row is invalid, nothing is created; `errors[] = {row, message}` (row = line in the
  file, header is line 1).
- Rows whose phone, email or TIN already exists (in the database or earlier in the file) are skipped and
  counted in `skipped_duplicates`; they are not errors. Imported customers get `source = import`.

Example:

```csv
type,name,phone,email,city
individual,Abebe Kebede,0922111111,,Adama
business,Sunshine Hotel,0933222222,info@sunshine.et,Hawassa
```

## 4. Permissions

| Key | Allows |
| --- | --- |
| `arki.customers.customer.read` | List, view, search, check duplicates; view contacts, sites, assets |
| `arki.customers.customer.create` | Create customers; import CSV |
| `arki.customers.customer.update` | Edit customers; add/edit/remove contacts; add/edit sites |
| `arki.customers.customer.merge` | See duplicate groups; merge |
| `arki.customers.customer.export` | CSV export |
| `arki.customers.asset.update` | Add and edit assets |

## 5. Not done yet

| Item | When |
| --- | --- |
| `GET /customers/{id}/history?fiscal_year_id=` (requests, jobs, invoices per year) | Step 6 onwards, when those records exist |
| Linking a customer to a portal login (`user_id`) and customer self sign-up | Identity extras (step 3b) |
| Map view of sites; distance-based team planning | Later |

## 6. Frontend checklist (admin, later)

- Customer list: `GET /customers?q=&type=&status=&page=` with a search box; columns code, name, phone, city, status.
- New customer form: debounce `POST /customers/check-duplicates` as the user types the phone/name; on 409
  show `details.matches` with "Open existing" or "Create anyway" (resend with `allow_duplicate: true`).
- Customer page tabs: details, contacts, sites (each with its assets), later requests and invoices.
- Phones can be typed any way; show what the API returns (`+251...`).
- Import page: upload → show dry-run result → "Import N customers" button sends `dry_run=false`.
