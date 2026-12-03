# CMS — website sections, media library, contact inbox

Module: `app/modules/cms`. Tables: `cms.site_sections`, `cms.section_versions`, `cms.media`,
`cms.form_submissions` (migration `0004_cms_tables`). Endpoints: [api.md](api.md) ("CMS and public website").
Content schemas: `app/modules/cms/content.py`.

```
Admin edits draft ──PUT /cms/sections/{key}──▶ draft      (preview: GET /cms/preview)
                  ──POST .../publish─────────▶ published  (website: GET /public/site-content)
                                               └─▶ section_versions (v1, v2, ...) ──restore──▶ draft
Website form ──POST /public/contact──▶ form_submissions ──▶ admin inbox /cms/messages
```

## 1. Sections: draft and publish

The public website is built from nine sections: `site`, `hero`, `services`, `about`, `advantages`, `process`,
`gallery`, `contact`, `footer`. Any other key is `404 NOT_FOUND`.

| Rule | Why |
| --- | --- |
| Each section has a `draft` (what staff edit) and `published` (what the website shows) | Edits can be reviewed before visitors see them |
| `PUT /cms/sections/{key}` saves the whole draft (creates the section the first time); the website does not change | |
| `POST /cms/sections/{key}/publish` copies the draft to `published`, adds 1 to `version`, sets `published_at` / `published_by` | `arki.cms.content.publish` is separate from editing, so an editor can prepare changes that a manager publishes |
| Publishing when the draft equals the published content is refused: `409 NOTHING_TO_PUBLISH` | No empty versions |
| `has_draft_changes` = draft differs from published (always true for a section never published) | The admin shows "unpublished changes" |
| `POST .../discard` puts the draft back to the published content; a section that was never published is removed | |
| `GET /public/site-content` returns only published sections, cached for 60 seconds (`Cache-Control: public, max-age=60`) | The website keeps its built-in text for sections not published yet |
| `GET /cms/preview` returns every saved draft | "Preview" in the admin |

## 2. Versions

Every publish stores a copy in `section_versions` (`section_key` + `version` are unique). `GET .../versions` lists
the newest 30. `POST .../versions/{n}/restore` copies version `n` into the **draft** only; publish it to make it
live (that creates a new version, so history is never rewritten).

## 3. Validation

`PUT /cms/sections/{key}` checks `content` against the section's model in `content.py`:

- unknown fields are refused; spaces at the start and end of text are removed;
- titles, headings and names (`title`, `heading`, `chip_title`, `cta_title`, `form_title`, `company_name`,
  `values[].name`, `items[].title`, `steps[].title`) must not be empty; other text may be empty;
- every text has a maximum length; lists have item limits (for example `process.steps` 2–4, `gallery.images` 0–12);
- images (`image`, `gallery.images[].src`) are a site path (`/images/hero.webp`, `/media/<file>`) or an `https://`
  address, at most 300 characters, never containing `..`;
- links (`contact.map_url`, `footer.facebook_url`, `footer.linkedin_url`) are optional `https://` addresses
  (an empty string counts as not set);
- emails must be valid; `advantages.items[].icon` is one of the fixed icon names.

Errors use the standard shape: `422 VALIDATION_ERROR` with `details.errors[] = {field, message, type}`, where
`field` is the path inside the body, e.g. `content.title` or `content.items.0.title`. All problems are listed at once.
The stored draft is the checked, cleaned content.

## 4. Media library

| Rule | Why |
| --- | --- |
| Upload with `POST /cms/media` (multipart `file`, optional `alt`) | |
| Only PNG, JPEG and WebP, recognised by the file's first bytes, never by its name or the browser's type: else `422 MEDIA_TYPE` | A renamed file cannot slip through |
| At most `MEDIA_MAX_BYTES` (default 5,000,000): else `413 MEDIA_TOO_LARGE` | |
| The file is saved in `MEDIA_DIR` (default `media/`, git-ignored) as `<uuid hex>.<png\|jpg\|webp>` and served at `/media/<file>` (outside `/api/v1`) | Names cannot be guessed or collide; the original name is kept in `original_name` |
| Use the returned `url` in section content (`image`, `gallery.images[].src`) | |
| Deleting an image that any section's draft **or** published content uses is refused: `409 MEDIA_IN_USE`, `details.sections` lists the keys | The live website never shows a broken image |
| Delete = soft delete of the row + removal of the file | |

In production put `MEDIA_DIR` on persistent storage (a volume), shared by all API replicas.

## 5. Contact form and inbox

| Rule | Why |
| --- | --- |
| `POST /public/contact` stores the message in `form_submissions` with status `new` and the sender's IP; answer `202 {"status":"received"}` | |
| Honeypot: the form has a hidden `website` field. If it is filled in, the answer is the same `202` but nothing is saved | Bots fill every field; people never see it |
| Rate limit: a 6th message from the same IP within 10 minutes gets `429 TOO_MANY_MESSAGES` | Stops flooding |
| Status: `new` → `read` → `archived` (any change allowed). The first move to `read` or `archived` records `read_at` and `read_by` | Shows who handled it |
| `GET /cms/messages?status=&q=` searches name, email, subject and message; `GET /cms/messages/counts` gives the tab numbers | |
| Delete is a soft delete | |

The `contact.received` notification (email to staff) comes with the notifications step.

## 6. Permissions

| Key | Allows |
| --- | --- |
| `arki.cms.page.update` | Edit, discard and restore sections; preview; versions; media library |
| `arki.cms.content.publish` | Publish sections |
| `arki.cms.message.read` | Read the contact inbox and counts |
| `arki.cms.message.update` | Change a message's status; delete messages |

Public endpoints (`/public/site-content`, `/public/contact`, `/media/...`) need no login.

## 7. Audit

Every admin change writes an audit row in the same transaction (public endpoints do not):

| Action | Entity / entity_id | When |
| --- | --- | --- |
| `cms.section_save` | `cms_section` / key | Draft saved |
| `cms.section_publish` | `cms_section` / key, `after.version` | Published |
| `cms.section_discard` | `cms_section` / key | Draft discarded |
| `cms.section_restore` | `cms_section` / key, `after.version` | Version restored into the draft |
| `cms.media_upload`, `cms.media_update`, `cms.media_delete` | `cms_media` / id | Media library |
| `cms.message_update`, `cms.message_delete` | `cms_message` / id | Contact inbox (status only; message text is not copied) |

## 8. Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `MEDIA_DIR` | `media` | Folder for uploaded images (created at start-up) |
| `MEDIA_MAX_BYTES` | `5000000` | Largest upload in bytes |

## 9. Not done yet

| Item | When |
| --- | --- |
| Pages, menus, posts, FAQs, testimonials, partners, team, site settings | Later CMS work |
| `contact.received` notification to staff | Notifications (step 7) |
| Image resizing / thumbnails; S3 storage | Later |
