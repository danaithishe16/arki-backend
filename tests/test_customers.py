"""Customers: phone format, CRUD, numbering, duplicates, merge, contacts, sites, assets, CSV, access."""

import pytest
from sqlalchemy import select

from app.core.models import AuditLog
from app.core.phone import normalize_phone
from app.modules.customers.models import Customer
from tests.conftest import API, login, make_client

STAFF_PASSWORD = "StaffPass123"

CUSTOMER = {
    "type": "business",
    "name": "Bole Heights Condominium",
    "phone": "0911 22 33 44",
    "email": "Facility@BoleHeights.et",
    "tin": "0012345678",
    "city": "Addis Ababa",
    "subcity": "Bole",
}


async def _create(admin, **overrides) -> dict:
    res = await admin.post(f"{API}/customers", json={**CUSTOMER, **overrides})
    assert res.status_code == 201, res.text
    return res.json()


# --- phone numbers -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0911223344", "+251911223344"),
        ("911223344", "+251911223344"),
        ("251911223344", "+251911223344"),
        ("+251 91 122 3344", "+251911223344"),
        ("+251-911-223344", "+251911223344"),
        ("00251911223344", "+251911223344"),
        ("0116623344", "+251116623344"),  # Addis landline
        ("0711223344", "+251711223344"),  # Safaricom
        ("+14155550100", "+14155550100"),  # foreign, kept
        ("12345", None),
        ("09112233", None),
        ("abc", None),
        ("", None),
    ],
)
def test_normalize_phone(raw: str, expected: str | None) -> None:
    assert normalize_phone(raw) == expected


# --- customers -----------------------------------------------------------------------------------------


async def test_create_customer_normalises_and_numbers(admin, db) -> None:
    first = await _create(admin)
    assert first["code"].startswith("CUS-") and first["code"].endswith("-00001")
    assert first["phone"] == "+251911223344"
    assert first["email"] == "facility@boleheights.et"
    assert first["status"] == "active" and first["source"] == "staff"
    second = await _create(
        admin, name="Abebe Kebede", type="individual", phone="0922000000", email=None, tin=None
    )
    assert second["code"].endswith("-00002")
    actions = (await db.scalars(select(AuditLog.action))).all()
    assert actions.count("customer.create") == 2


async def test_customer_validation(admin) -> None:
    cases = [
        {"phone": "12345"},
        {"tin": "12-34"},
        {"type": "company"},
        {"name": "   "},
        {"preferred_channel": "email", "email": None},
    ]
    for case in cases:
        res = await admin.post(f"{API}/customers", json={**CUSTOMER, **case})
        assert res.status_code == 422, case


async def test_duplicate_phone_email_or_tin_is_refused(admin) -> None:
    original = await _create(admin)
    for change in (
        {"phone": "+251911223344", "email": None, "tin": None},  # same phone, other format
        {"phone": "0933000000", "email": "FACILITY@boleheights.et", "tin": None},
        {"phone": "0933000000", "email": None, "tin": "0012345678"},
    ):
        res = await admin.post(f"{API}/customers", json={**CUSTOMER, **change})
        assert res.status_code == 409, change
        body = res.json()
        assert body["code"] == "CUSTOMER_DUPLICATE"
        assert body["details"]["matches"][0]["customer"]["id"] == original["id"]
    forced = await admin.post(f"{API}/customers", json={**CUSTOMER, "allow_duplicate": True})
    assert forced.status_code == 201


async def test_check_duplicates_explains_matches(admin) -> None:
    original = await _create(admin)
    res = await admin.post(
        f"{API}/customers/check-duplicates", json={"name": "bole heights", "phone": "0911223344"}
    )
    assert res.status_code == 200
    assert res.json() == [
        {
            "customer": {
                "id": original["id"],
                "code": original["code"],
                "type": "business",
                "name": "Bole Heights Condominium",
                "phone": "+251911223344",
                "email": "facility@boleheights.et",
                "tin": "0012345678",
                "status": "active",
            },
            "reasons": ["phone", "name"],
        }
    ]
    none = await admin.post(f"{API}/customers/check-duplicates", json={"phone": "0944000000"})
    assert none.json() == []


async def test_update_list_and_search(admin) -> None:
    c = await _create(admin)
    other = await _create(
        admin, name="Adama Water Office", type="government", phone="0221112233", email=None, tin=None
    )
    res = await admin.put(
        f"{API}/customers/{c['id']}", json={"status": "inactive", "name": None, "notes": "Gate code 12"}
    )
    assert res.status_code == 200
    assert res.json()["status"] == "inactive"
    assert res.json()["name"] == "Bole Heights Condominium"  # null = no change for required fields
    taken = await admin.put(f"{API}/customers/{other['id']}", json={"phone": "0911223344"})
    assert taken.status_code == 409

    assert (await admin.get(f"{API}/customers", params={"q": "adama"})).json()["total"] == 1
    assert (await admin.get(f"{API}/customers", params={"q": "+25191122"})).json()["total"] == 1
    assert (await admin.get(f"{API}/customers", params={"status": "inactive"})).json()["total"] == 1
    assert (await admin.get(f"{API}/customers", params={"type": "government"})).json()["total"] == 1
    assert (await admin.get(f"{API}/customers/{c['id']}")).json()["notes"] == "Gate code 12"


# --- contacts, sites, assets ---------------------------------------------------------------------------


async def test_contacts_have_one_primary(admin) -> None:
    cid = (await _create(admin))["id"]
    url = f"{API}/customers/{cid}/contacts"
    first = (await admin.post(url, json={"name": "Hana", "phone": "0911000001", "is_primary": True})).json()
    second = (await admin.post(url, json={"name": "Dawit", "email": "d@x.et", "is_primary": True})).json()
    contacts = (await admin.get(url)).json()
    assert [(c["name"], c["is_primary"]) for c in contacts] == [("Dawit", True), ("Hana", False)]
    assert (await admin.post(url, json={"name": "No way to reach"})).status_code == 422

    res = await admin.put(f"{url}/{first['id']}", json={"is_primary": True, "role": "Manager"})
    assert res.json()["is_primary"] is True and res.json()["role"] == "Manager"
    assert [c["is_primary"] for c in (await admin.get(url)).json()] == [True, False]

    assert (await admin.delete(f"{url}/{second['id']}")).status_code == 204
    assert [c["name"] for c in (await admin.get(url)).json()] == ["Hana"]


async def test_sites_and_assets(admin) -> None:
    cid = (await _create(admin))["id"]
    res = await admin.post(
        f"{API}/customers/{cid}/sites",
        json={"name": "Block A", "subcity": "Bole", "latitude": "8.995", "longitude": "38.789"},
    )
    assert res.status_code == 201, res.text
    site = res.json()
    assert site["latitude"] == "8.995000"
    bad = await admin.post(f"{API}/customers/{cid}/sites", json={"name": "Half", "latitude": "9"})
    assert bad.status_code == 422  # both coordinates or neither

    sid = site["id"]
    res = await admin.post(
        f"{API}/sites/{sid}/assets",
        json={
            "asset_type": "overhead_tank",
            "name": "Roof tank 1",
            "capacity_m3": "5",
            "attributes": {"floors": 12},
        },
    )
    assert res.status_code == 201, res.text
    asset = res.json()
    assert asset["capacity_m3"] == "5.00" and asset["attributes"] == {"floors": 12}
    assert (
        await admin.post(f"{API}/sites/{sid}/assets", json={"asset_type": "bucket", "name": "x"})
    ).status_code == 422

    res = await admin.put(
        f"{API}/sites/{sid}/assets/{asset['id']}", json={"is_active": False, "material": "plastic"}
    )
    assert res.json()["is_active"] is False and res.json()["material"] == "plastic"
    assert len((await admin.get(f"{API}/sites/{sid}/assets")).json()) == 1

    res = await admin.put(
        f"{API}/sites/{sid}", json={"latitude": None, "longitude": None, "landmark": "Near Edna Mall"}
    )
    assert res.json()["latitude"] is None and res.json()["landmark"] == "Near Edna Mall"
    assert (await admin.get(f"{API}/customers/{cid}/sites")).json()[0]["name"] == "Block A"


# --- duplicates and merge ------------------------------------------------------------------------------


async def test_duplicate_groups_and_merge(admin, db) -> None:
    keep = await _create(admin, email=None)
    dup = await _create(
        admin, name="Bole Heights Condo", email="facility@boleheights.et", tin=None, allow_duplicate=True
    )
    await admin.post(f"{API}/customers/{dup['id']}/contacts", json={"name": "Hana", "phone": "0911000001"})
    site = (await admin.post(f"{API}/customers/{dup['id']}/sites", json={"name": "Block B"})).json()

    groups = (await admin.get(f"{API}/customers/duplicates")).json()
    assert [(g["match_on"], g["value"], len(g["customers"])) for g in groups] == [
        ("phone", "+251911223344", 2)
    ]

    res = await admin.post(f"{API}/customers/merge", json={"source_id": dup["id"], "target_id": keep["id"]})
    assert res.status_code == 200, res.text
    body = res.json()
    assert (body["moved_contacts"], body["moved_sites"]) == (1, 1)
    assert body["target"]["email"] == "facility@boleheights.et"  # filled from the duplicate

    assert (await admin.get(f"{API}/customers/{dup['id']}")).status_code == 404
    assert (await admin.get(f"{API}/sites/{site['id']}")).json()["customer_id"] == keep["id"]
    assert len((await admin.get(f"{API}/customers/{keep['id']}/contacts")).json()) == 1
    assert (await admin.get(f"{API}/customers/duplicates")).json() == []
    merged = await db.scalar(select(Customer).where(Customer.code == dup["code"]))
    assert str(merged.merged_into_id) == keep["id"] and merged.deleted_at is not None

    same = await admin.post(f"{API}/customers/merge", json={"source_id": keep["id"], "target_id": keep["id"]})
    assert same.status_code == 422 and same.json()["code"] == "MERGE_SAME_CUSTOMER"


# --- CSV -----------------------------------------------------------------------------------------------


async def test_export_csv(admin) -> None:
    await _create(admin, name="ሰላም ሆቴል")  # Amharic name survives the round trip
    res = await admin.get(f"{API}/customers/export")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/csv")
    assert "attachment" in res.headers["content-disposition"]
    text = res.content.decode("utf-8-sig")
    lines = text.strip().splitlines()
    assert lines[0].startswith("code,type,name,phone")
    assert "ሰላም ሆቴል" in lines[1] and len(lines) == 2


def _csv(*rows: str) -> dict:
    content = "\n".join(["type,name,phone,email,city", *rows]).encode("utf-8-sig")
    return {"file": ("customers.csv", content, "text/csv")}


async def test_import_csv_checks_then_creates(admin) -> None:
    await _create(admin)  # phone 0911223344 already exists
    good = _csv(
        "individual,Abebe Kebede,0922111111,,Adama",
        "business,Sunshine Hotel,0933222222,info@sunshine.et,Hawassa",
        "business,Duplicate of existing,0911223344,,",
        "individual,Same phone twice,0922111111,,",
        "",
    )
    check = await admin.post(f"{API}/customers/import", files=good)  # dry run is the default
    assert check.json() == {"dry_run": True, "created": 0, "skipped_duplicates": 2, "errors": []}
    assert (await admin.get(f"{API}/customers")).json()["total"] == 1

    done = await admin.post(f"{API}/customers/import", params={"dry_run": False}, files=good)
    assert done.json()["created"] == 2
    listing = (await admin.get(f"{API}/customers", params={"q": "sunshine"})).json()
    assert listing["items"][0]["source"] == "import"

    bad = _csv("individual,Ok Person,0944000000,,", "company,Bad Type,0955000000,,", "individual,No Phone,,,")
    res = await admin.post(f"{API}/customers/import", params={"dry_run": False}, files=bad)
    body = res.json()
    assert body["created"] == 0  # all or nothing
    assert [e["row"] for e in body["errors"]] == [3, 4]

    wrong_header = {"file": ("c.csv", b"kind,full_name\nx,y\n", "text/csv")}
    res = await admin.post(f"{API}/customers/import", files=wrong_header)
    assert res.status_code == 422 and res.json()["code"] == "IMPORT_INVALID_FILE"
    assert res.json()["details"]["missing"] == ["type", "name", "phone"]


# --- permissions ---------------------------------------------------------------------------------------


async def test_customer_permissions(admin) -> None:
    role = (
        await admin.post(
            f"{API}/roles",
            json={"name": "Customer service", "permission_keys": ["arki.customers.customer.read"]},
        )
    ).json()
    res = await admin.post(
        f"{API}/users",
        json={
            "first_name": "Sara",
            "last_name": "Tesfaye",
            "email": "cs@example.com",
            "password": STAFF_PASSWORD,
            "role_ids": [role["id"]],
        },
    )
    assert res.status_code == 201, res.text
    c = await _create(admin)
    site = (await admin.post(f"{API}/customers/{c['id']}/sites", json={"name": "Main"})).json()
    async with make_client() as staff:
        await login(staff, "cs@example.com", STAFF_PASSWORD)
        assert (await staff.get(f"{API}/customers")).status_code == 200
        checks = [
            (staff.post(f"{API}/customers", json={**CUSTOMER, "phone": "0999999999"}), "customer.create"),
            (staff.put(f"{API}/customers/{c['id']}", json={"notes": "x"}), "customer.update"),
            (staff.get(f"{API}/customers/duplicates"), "customer.merge"),
            (staff.get(f"{API}/customers/export"), "customer.export"),
            (
                staff.post(f"{API}/sites/{site['id']}/assets", json={"asset_type": "other", "name": "x"}),
                "asset.update",
            ),
        ]
        for call, key in checks:
            res = await call
            assert res.status_code == 403, key
            assert res.json()["details"]["permission"] == f"arki.customers.{key}"
    async with make_client() as anonymous:
        assert (await anonymous.get(f"{API}/customers")).status_code == 401
