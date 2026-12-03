"""CMS: section drafts, validation, publish, discard, versions, preview, public content, media library,
contact form (honeypot, rate limit) and inbox, permissions."""

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.models import AuditLog
from app.modules.cms.models import FormSubmission, Media
from tests.conftest import API, login, make_client

STAFF_PASSWORD = "StaffPass123"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 32

PROCESS = {
    "eyebrow": "How we work",
    "title": "Four simple steps",
    "lead": "",
    "steps": [{"title": "Book", "text": "Call or book online."}, {"title": "Clean", "text": ""}],
}
HERO = {
    "badge": "Since 2015",
    "title_before": "Clean water,",
    "title_highlight": "safe",
    "title_after": "homes",
    "description": "Tank cleaning and water testing.",
    "primary_cta": "Book now",
    "secondary_cta": "Our services",
    "image": "/images/hero.webp",
    "stat_value": "500+",
    "stat_label": "Tanks cleaned",
    "chip_title": "Certified",
    "chip_text": "Lab-tested results",
}
FOOTER = {"description": "Arki", "facebook_url": "https://facebook.com/arki", "copyright": "© Arki"}
CONTACT = {
    "name": "Abebe Kebede",
    "email": "abebe@example.com",
    "phone": "+251911000000",
    "subject": "Tank cleaning",
    "message": "Please call me.",
}


@pytest.fixture
def media_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "media_dir", str(tmp_path))
    return tmp_path


async def _save(admin, key: str, content: dict) -> dict:
    res = await admin.put(f"{API}/cms/sections/{key}", json={"content": content})
    assert res.status_code == 200, res.text
    return res.json()


async def _upload(admin, data: bytes = PNG, name: str = "hero.png", alt: str | None = None):
    form = {"alt": alt} if alt is not None else {}
    return await admin.post(f"{API}/cms/media", files={"file": (name, data, "image/png")}, data=form)


# --- sections ------------------------------------------------------------------------------------------


async def test_save_draft_and_read_back(admin, db) -> None:
    section = await _save(admin, "process", {**PROCESS, "title": "  Four simple steps  "})
    assert section["key"] == "process"
    assert section["draft"]["title"] == "Four simple steps"  # stripped
    assert section["published"] is None and section["version"] == 0
    assert section["has_draft_changes"] is True
    assert section["updated_by_name"] == "Super Admin"
    assert section["published_by_name"] is None
    assert (await admin.get(f"{API}/cms/sections/process")).json()["draft"] == section["draft"]
    assert [s["key"] for s in (await admin.get(f"{API}/cms/sections")).json()] == ["process"]
    assert (await admin.get(f"{API}/cms/sections/hero")).status_code == 404  # never saved
    assert (await admin.get(f"{API}/cms/sections/unknown")).status_code == 404
    res = await admin.put(f"{API}/cms/sections/unknown", json={"content": PROCESS})
    assert res.status_code == 404 and res.json()["code"] == "NOT_FOUND"
    log = await db.scalar(select(AuditLog).where(AuditLog.action == "cms.section_save"))
    assert log.entity == "cms_section" and log.entity_id == "process"


async def test_section_validation_error_paths(admin) -> None:
    bad = {
        **PROCESS,
        "title": "   ",
        "steps": [{"title": "", "text": "x"}, {"title": "ok", "text": "y" * 301}],
        "extra": 1,
    }
    res = await admin.put(f"{API}/cms/sections/process", json={"content": bad})
    assert res.status_code == 422
    body = res.json()
    assert body["code"] == "VALIDATION_ERROR"
    fields = {e["field"] for e in body["details"]["errors"]}
    assert fields == {"content.title", "content.steps.0.title", "content.steps.1.text", "content.extra"}
    assert all(e["message"] for e in body["details"]["errors"])

    cases = [
        ("hero", {**HERO, "image": "/images/../secret"}, "content.image"),
        ("hero", {**HERO, "image": "images/hero.webp"}, "content.image"),
        ("hero", {**HERO, "image": "http://example.com/a.png"}, "content.image"),
        ("footer", {**FOOTER, "facebook_url": "http://facebook.com/arki"}, "content.facebook_url"),
        ("process", {**PROCESS, "steps": PROCESS["steps"][:1]}, "content.steps"),
        (
            "advantages",
            {
                "eyebrow": "",
                "title": "Why",
                "lead": "",
                "items": [{"icon": "rocket", "title": "x", "text": ""}],
            },
            "content.items.0.icon",
        ),
    ]
    for key, content, field in cases:
        res = await admin.put(f"{API}/cms/sections/{key}", json={"content": content})
        assert res.status_code == 422, (key, field)
        assert field in {e["field"] for e in res.json()["details"]["errors"]}, res.text

    # https image and empty optional URL are fine
    await _save(admin, "hero", {**HERO, "image": "https://cdn.example.com/a.png"})
    footer = await _save(admin, "footer", {**FOOTER, "facebook_url": None})
    assert footer["draft"]["facebook_url"] is None and footer["draft"]["linkedin_url"] is None


async def test_publish_public_content_and_preview(admin, client, db) -> None:
    await _save(admin, "process", PROCESS)
    public = await client.get(f"{API}/public/site-content")
    assert public.status_code == 200 and public.json() == {"sections": {}}
    assert public.headers["cache-control"] == "public, max-age=60"

    res = await admin.post(f"{API}/cms/sections/process/publish")
    assert res.status_code == 200, res.text
    section = res.json()
    assert section["version"] == 1 and section["published"] == section["draft"]
    assert section["has_draft_changes"] is False and section["published_by_name"] == "Super Admin"
    assert section["published_at"]
    log = await db.scalar(select(AuditLog).where(AuditLog.action == "cms.section_publish"))
    assert log.after == {"version": 1}

    again = await admin.post(f"{API}/cms/sections/process/publish")
    assert again.status_code == 409 and again.json()["code"] == "NOTHING_TO_PUBLISH"
    assert (await admin.post(f"{API}/cms/sections/hero/publish")).status_code == 404

    await _save(admin, "process", {**PROCESS, "title": "Draft title"})
    async with make_client() as anonymous:
        live = (await anonymous.get(f"{API}/public/site-content")).json()["sections"]
    assert live["process"]["title"] == "Four simple steps"
    preview = (await admin.get(f"{API}/cms/preview")).json()["sections"]
    assert preview["process"]["title"] == "Draft title"


async def test_discard_draft(admin, client) -> None:
    # never published: the section is removed
    await _save(admin, "process", PROCESS)
    assert (await admin.post(f"{API}/cms/sections/process/discard")).status_code == 204
    assert (await admin.get(f"{API}/cms/sections/process")).status_code == 404
    # published: the draft goes back to the published content
    await _save(admin, "process", PROCESS)
    await admin.post(f"{API}/cms/sections/process/publish")
    await _save(admin, "process", {**PROCESS, "title": "Changed"})
    assert (await admin.post(f"{API}/cms/sections/process/discard")).status_code == 204
    section = (await admin.get(f"{API}/cms/sections/process")).json()
    assert section["draft"]["title"] == "Four simple steps" and section["has_draft_changes"] is False
    assert (await admin.post(f"{API}/cms/sections/hero/discard")).status_code == 404


async def test_versions_and_restore(admin, db) -> None:
    await _save(admin, "process", PROCESS)
    await admin.post(f"{API}/cms/sections/process/publish")
    await _save(admin, "process", {**PROCESS, "title": "Second"})
    await admin.post(f"{API}/cms/sections/process/publish")
    versions = (await admin.get(f"{API}/cms/sections/process/versions")).json()
    assert [v["version"] for v in versions] == [2, 1]
    assert versions[1]["content"]["title"] == "Four simple steps"
    assert versions[0]["published_by_name"] == "Super Admin"

    res = await admin.post(f"{API}/cms/sections/process/versions/1/restore")
    assert res.status_code == 200, res.text
    section = res.json()
    assert section["draft"]["title"] == "Four simple steps"
    assert section["published"]["title"] == "Second" and section["has_draft_changes"] is True
    assert (await admin.post(f"{API}/cms/sections/process/versions/9/restore")).status_code == 404
    assert (await db.scalar(select(AuditLog).where(AuditLog.action == "cms.section_restore"))) is not None


# --- media ---------------------------------------------------------------------------------------------


async def test_media_upload_list_update(admin, media_dir, db) -> None:
    res = await _upload(admin, alt="Clean tank")
    assert res.status_code == 201, res.text
    media = res.json()
    assert media["content_type"] == "image/png" and media["size"] == len(PNG)
    assert media["url"].startswith("/media/") and media["url"].endswith(".png")
    assert media["original_name"] == "hero.png" and media["alt"] == "Clean tank"
    file_name = media["url"].removeprefix("/media/")
    assert (media_dir / file_name).read_bytes() == PNG

    for data, ctype, ext in ((JPEG, "image/jpeg", ".jpg"), (WEBP, "image/webp", ".webp")):
        other = (await _upload(admin, data, name="photo.bin")).json()
        assert other["content_type"] == ctype and other["url"].endswith(ext)

    page = (await admin.get(f"{API}/cms/media", params={"page_size": 2})).json()
    assert page["total"] == 3 and len(page["items"]) == 2
    assert page["items"][0]["content_type"] == "image/webp"  # newest first

    updated = await admin.put(f"{API}/cms/media/{media['id']}", json={"alt": "Roof tank"})
    assert updated.status_code == 200 and updated.json()["alt"] == "Roof tank"
    actions = (await db.scalars(select(AuditLog.action))).all()
    assert actions.count("cms.media_upload") == 3 and "cms.media_update" in actions


async def test_media_rejects_wrong_type_and_large_files(admin, media_dir, monkeypatch) -> None:
    res = await _upload(admin, b"hello, this is text", name="fake.png")
    assert res.status_code == 422 and res.json()["code"] == "MEDIA_TYPE"
    monkeypatch.setattr(settings, "media_max_bytes", 40)
    res = await _upload(admin, PNG + b"\x00" * 10)
    assert res.status_code == 413 and res.json()["code"] == "MEDIA_TOO_LARGE"
    assert list(media_dir.iterdir()) == []


async def test_media_in_use_cannot_be_deleted(admin, media_dir, db) -> None:
    media = (await _upload(admin)).json()
    await _save(admin, "hero", {**HERO, "image": media["url"]})
    res = await admin.delete(f"{API}/cms/media/{media['id']}")
    assert res.status_code == 409
    assert res.json()["code"] == "MEDIA_IN_USE" and res.json()["details"]["sections"] == ["hero"]

    # still used by the published content after the draft changes
    await admin.post(f"{API}/cms/sections/hero/publish")
    await _save(admin, "hero", HERO)
    assert (await admin.delete(f"{API}/cms/media/{media['id']}")).status_code == 409

    await admin.post(f"{API}/cms/sections/hero/publish")
    assert (await admin.delete(f"{API}/cms/media/{media['id']}")).status_code == 204
    assert list(media_dir.iterdir()) == []
    assert (await admin.get(f"{API}/cms/media")).json()["total"] == 0
    row = await db.scalar(select(Media).where(Media.id.is_not(None)))
    assert row.deleted_at is not None  # soft delete
    assert (await admin.delete(f"{API}/cms/media/{media['id']}")).status_code == 404


async def test_media_delete_ignores_missing_file(admin, media_dir) -> None:
    media = (await _upload(admin)).json()
    (media_dir / media["url"].removeprefix("/media/")).unlink()
    assert (await admin.delete(f"{API}/cms/media/{media['id']}")).status_code == 204


async def test_uploaded_media_is_served(admin) -> None:
    """Uses the app's mounted media folder (a temp folder set in conftest)."""
    media = (await _upload(admin)).json()
    res = await admin.get(media["url"])
    assert res.status_code == 200 and res.content == PNG


# --- contact form and inbox ----------------------------------------------------------------------------


async def test_contact_form_saves_message(client, db) -> None:
    res = await client.post(f"{API}/public/contact", json={**CONTACT, "email": "Abebe@Example.com"})
    assert res.status_code == 202 and res.json() == {"status": "received"}
    row = await db.scalar(select(FormSubmission))
    assert row.status == "new" and row.email == "abebe@example.com" and row.ip == "127.0.0.1"
    assert (await db.scalars(select(AuditLog))).all() == []  # public: no audit rows


async def test_contact_honeypot_saves_nothing(client, db) -> None:
    res = await client.post(f"{API}/public/contact", json={**CONTACT, "website": "http://spam.example"})
    assert res.status_code == 202 and res.json() == {"status": "received"}
    assert (await db.scalars(select(FormSubmission))).all() == []


async def test_contact_rate_limit(client, db) -> None:
    for _ in range(5):
        assert (await client.post(f"{API}/public/contact", json=CONTACT)).status_code == 202
    res = await client.post(f"{API}/public/contact", json=CONTACT)
    assert res.status_code == 429 and res.json()["code"] == "TOO_MANY_MESSAGES"
    assert len((await db.scalars(select(FormSubmission))).all()) == 5


async def test_message_inbox(admin, db) -> None:
    await admin.post(f"{API}/public/contact", json=CONTACT)
    await admin.post(
        f"{API}/public/contact",
        json={**CONTACT, "name": "Sara", "email": "sara@example.com", "subject": "", "message": "Water test"},
    )
    page = (await admin.get(f"{API}/cms/messages")).json()
    assert page["total"] == 2
    assert page["items"][0]["name"] == "Sara"  # newest first
    assert page["items"][0]["subject"] is None and page["items"][0]["read_by_name"] is None
    assert (await admin.get(f"{API}/cms/messages", params={"q": "WATER"})).json()["total"] == 1
    assert (await admin.get(f"{API}/cms/messages", params={"q": "tank clean"})).json()["total"] == 1
    assert (await admin.get(f"{API}/cms/messages/counts")).json() == {"new": 2, "read": 0, "archived": 0}

    message_id = page["items"][0]["id"]
    res = await admin.put(f"{API}/cms/messages/{message_id}", json={"status": "read"})
    assert res.status_code == 200, res.text
    read = res.json()
    assert read["status"] == "read" and read["read_at"] and read["read_by_name"] == "Super Admin"
    archived = (await admin.put(f"{API}/cms/messages/{message_id}", json={"status": "archived"})).json()
    assert archived["read_at"] == read["read_at"]  # first read is kept
    assert (await admin.get(f"{API}/cms/messages", params={"status": "archived"})).json()["total"] == 1
    assert (await admin.get(f"{API}/cms/messages/{message_id}")).json()["status"] == "archived"
    bad = await admin.put(f"{API}/cms/messages/{message_id}", json={"status": "spam"})
    assert bad.status_code == 422

    assert (await admin.delete(f"{API}/cms/messages/{message_id}")).status_code == 204
    assert (await admin.get(f"{API}/cms/messages/{message_id}")).status_code == 404
    assert (await admin.get(f"{API}/cms/messages/counts")).json() == {"new": 1, "read": 0, "archived": 0}
    actions = (await db.scalars(select(AuditLog.action))).all()
    assert actions.count("cms.message_update") == 2 and "cms.message_delete" in actions


# --- permissions ---------------------------------------------------------------------------------------


async def _staff_with(admin, email: str, keys: list[str]) -> None:
    role = (await admin.post(f"{API}/roles", json={"name": email, "permission_keys": keys})).json()
    res = await admin.post(
        f"{API}/users",
        json={
            "first_name": "Sara",
            "last_name": "Tesfaye",
            "email": email,
            "password": STAFF_PASSWORD,
            "role_ids": [role["id"]],
        },
    )
    assert res.status_code == 201, res.text


async def test_cms_permissions(admin, media_dir) -> None:
    await _save(admin, "process", PROCESS)
    await _staff_with(admin, "cs@example.com", ["arki.customers.customer.read"])
    async with make_client() as staff:
        await login(staff, "cs@example.com", STAFF_PASSWORD)
        checks = [
            (staff.get(f"{API}/cms/sections"), "page.update"),
            (staff.put(f"{API}/cms/sections/process", json={"content": PROCESS}), "page.update"),
            (staff.post(f"{API}/cms/sections/process/publish"), "content.publish"),
            (staff.get(f"{API}/cms/preview"), "page.update"),
            (staff.get(f"{API}/cms/media"), "page.update"),
            (staff.post(f"{API}/cms/media", files={"file": ("a.png", PNG, "image/png")}), "page.update"),
            (staff.get(f"{API}/cms/messages"), "message.read"),
            (staff.get(f"{API}/cms/messages/counts"), "message.read"),
        ]
        for call, key in checks:
            res = await call
            assert res.status_code == 403, key
            assert res.json()["details"]["permission"] == f"arki.cms.{key}"
        assert (await staff.get(f"{API}/public/site-content")).status_code == 200

    # an editor can save but not publish, and cannot change messages with read access only
    await _staff_with(admin, "editor@example.com", ["arki.cms.page.update", "arki.cms.message.read"])
    async with make_client() as editor:
        await login(editor, "editor@example.com", STAFF_PASSWORD)
        assert (await editor.put(f"{API}/cms/sections/process", json={"content": PROCESS})).status_code == 200
        res = await editor.post(f"{API}/cms/sections/process/publish")
        assert res.status_code == 403 and res.json()["details"]["permission"] == "arki.cms.content.publish"
        assert (await editor.get(f"{API}/cms/messages")).status_code == 200
        res = await editor.put(f"{API}/cms/messages/{'0' * 32}", json={"status": "read"})
        assert res.status_code == 403 and res.json()["details"]["permission"] == "arki.cms.message.update"
    async with make_client() as anonymous:
        assert (await anonymous.get(f"{API}/cms/sections")).status_code == 401
