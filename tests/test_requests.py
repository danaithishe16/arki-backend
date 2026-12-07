"""Service requests: website booking (lead customer, honeypot, rate limit), staff create, list and counts,
status moves, assignment, notes and timeline, edits, permissions."""

from datetime import date, timedelta
from uuid import UUID

import pytest
from sqlalchemy import select

from app.core.models import AuditLog
from app.modules.customers.models import Customer, Site
from app.modules.requests.models import RequestEvent, ServiceRequest
from tests.conftest import API, login, make_client

STAFF_PASSWORD = "StaffPass123"

FORM = {
    "fields": [
        {
            "key": "tank_count",
            "type": "number",
            "label": {"en": "Tanks"},
            "required": True,
            "min": 1,
            "max": 10,
        },
        {"key": "preferred_date", "type": "date", "label": {"en": "Preferred date"}},
        {"key": "notes", "type": "textarea", "label": {"en": "Notes"}},
    ]
}

SERVICE = {
    "code": "tank-cleaning",
    "category": "cleaning",
    "name": {"en": "Water tank cleaning"},
    "short_name": {"en": "Tank cleaning"},
}

BOOKING = {
    "service_code": "tank-cleaning",
    "name": "Abebe Kebede",
    "phone": "0911 22 33 44",
    "email": "Abebe@Example.com",
    "answers": {"tank_count": 2, "preferred_date": "2027-01-15", "notes": "  gate is blue  "},
}


async def _service(admin, form: dict | None = FORM, **overrides) -> dict:
    res = await admin.post(f"{API}/services", json={**SERVICE, **overrides})
    assert res.status_code == 201, res.text
    service = res.json()
    if form:
        res = await admin.put(f"{API}/services/{service['id']}/form-schema", json=form)
        assert res.status_code == 200, res.text
    return service


async def _customer(admin, **overrides) -> dict:
    body = {"type": "individual", "name": "Sara Tesfaye", "phone": "0922000000", **overrides}
    res = await admin.post(f"{API}/customers", json=body)
    assert res.status_code == 201, res.text
    return res.json()


async def _request(admin, customer: dict, service: dict, **overrides) -> dict:
    body = {
        "customer_id": customer["id"],
        "service_id": service["id"],
        "answers": {"tank_count": 1},
        **overrides,
    }
    res = await admin.post(f"{API}/service-requests", json=body)
    assert res.status_code == 201, res.text
    return res.json()


async def _staff_with(admin, email: str, keys: list[str], user_type: str = "staff") -> dict:
    role = (await admin.post(f"{API}/roles", json={"name": email, "permission_keys": keys})).json()
    res = await admin.post(
        f"{API}/users",
        json={
            "first_name": "Kebede",
            "last_name": email.split("@")[0].title(),
            "email": email,
            "password": STAFF_PASSWORD,
            "user_type": user_type,
            "role_ids": [role["id"]],
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


async def _admin_id(admin) -> str:
    return (await admin.get(f"{API}/me")).json()["id"]


# --- website booking -----------------------------------------------------------------------------------


async def test_public_booking_creates_lead_request_and_event(admin, db) -> None:
    await _service(admin)
    async with make_client() as anonymous:
        res = await anonymous.post(f"{API}/public/service-requests", json=BOOKING)
    assert res.status_code == 202, res.text
    body = res.json()
    assert body["status"] == "new" and body["number"].startswith("REQ-") and body["number"].endswith("-00001")

    customer = await db.scalar(select(Customer))
    assert customer.status == "lead" and customer.source == "web" and customer.type == "individual"
    assert customer.phone == "+251911223344" and customer.email == "abebe@example.com"
    assert customer.code.startswith("CUS-")

    req = await db.scalar(select(ServiceRequest))
    assert req.channel == "web" and req.customer_id == customer.id and req.form_version == 1
    assert req.answers == {"tank_count": 2, "preferred_date": "2027-01-15", "notes": "gate is blue"}
    assert req.requested_date == date(2027, 1, 15)
    assert req.contact_name == "Abebe Kebede" and req.contact_phone == "+251911223344"
    assert req.contact_email == "abebe@example.com" and req.ip == "127.0.0.1"
    event = await db.scalar(select(RequestEvent))
    assert event.kind == "created" and event.actor_id is None and event.to_status == "new"
    actions = (await db.scalars(select(AuditLog.action))).all()
    assert "service_request.web_create" in actions and "customer.create" in actions

    detail = (await admin.get(f"{API}/service-requests/{req.id}")).json()
    assert detail["customer"]["status"] == "lead" and detail["created_by_name"] is None
    assert detail["form"]["fields"][0]["key"] == "tank_count" and detail["site"] is None


async def test_public_booking_reuses_customer_by_phone(admin, client, db) -> None:
    await _service(admin)
    existing = await _customer(admin, phone="+251911223344", name="Abebe K.")
    res = await client.post(f"{API}/public/service-requests", json={**BOOKING, "phone": "251911223344"})
    assert res.status_code == 202, res.text
    res = await client.post(f"{API}/public/service-requests", json=BOOKING)
    assert res.status_code == 202, res.text
    assert len((await db.scalars(select(Customer))).all()) == 1
    rows = (await db.scalars(select(ServiceRequest))).all()
    assert len(rows) == 2 and {str(r.customer_id) for r in rows} == {existing["id"]}


async def test_public_booking_errors(admin, client, db) -> None:
    await _service(admin)
    res = await client.post(f"{API}/public/service-requests", json={**BOOKING, "answers": {"tank_count": 0}})
    assert res.status_code == 422 and res.json()["code"] == "FORM_INVALID"
    assert res.json()["details"]["errors"] == [{"field": "tank_count", "message": "Must be at least 1"}]

    res = await client.post(f"{API}/public/service-requests", json={**BOOKING, "phone": "12345"})
    assert res.status_code == 422 and res.json()["code"] == "VALIDATION_ERROR"
    assert res.json()["details"]["errors"][0]["field"] == "phone"

    res = await client.post(f"{API}/public/service-requests", json={**BOOKING, "service_code": "nope"})
    assert res.status_code == 404 and res.json()["code"] == "NOT_FOUND"

    hidden = await _service(admin, form=None, code="hidden-service")
    await admin.post(f"{API}/services/{hidden['id']}/deactivate")
    res = await client.post(
        f"{API}/public/service-requests", json={**BOOKING, "service_code": "hidden-service"}
    )
    assert res.status_code == 404

    plain = await _service(admin, form=None, code="water-test")
    res = await client.post(f"{API}/public/service-requests", json={**BOOKING, "service_code": "water-test"})
    assert res.status_code == 422 and res.json()["details"]["errors"][0]["field"] == "_form"
    assert (await db.scalars(select(ServiceRequest))).all() == []

    res = await client.post(
        f"{API}/public/service-requests", json={**BOOKING, "service_code": plain["code"], "answers": {}}
    )
    assert res.status_code == 202
    req = await db.scalar(select(ServiceRequest))
    assert req.form_version is None and req.answers == {} and req.requested_date is None


async def test_public_booking_honeypot_saves_nothing(admin, client, db) -> None:
    await _service(admin)
    res = await client.post(f"{API}/public/service-requests", json={**BOOKING, "website": "http://spam"})
    assert res.status_code == 202 and res.json()["number"].startswith("REQ-")
    assert (await db.scalars(select(ServiceRequest))).all() == []
    assert (await db.scalars(select(Customer))).all() == []


async def test_public_booking_rate_limit(admin, client, db) -> None:
    await _service(admin)
    for _ in range(5):
        assert (await client.post(f"{API}/public/service-requests", json=BOOKING)).status_code == 202
    res = await client.post(f"{API}/public/service-requests", json=BOOKING)
    assert res.status_code == 429 and res.json()["code"] == "TOO_MANY_REQUESTS"
    assert len((await db.scalars(select(ServiceRequest))).all()) == 5


# --- staff create, list, counts ------------------------------------------------------------------------


async def test_staff_create_checks(admin, db) -> None:
    service = await _service(admin)
    customer = await _customer(admin)
    other = await _customer(admin, name="Other Ltd", type="business", phone="0933000000")
    site = (await admin.post(f"{API}/customers/{customer['id']}/sites", json={"name": "Home"})).json()
    other_site = (await admin.post(f"{API}/customers/{other['id']}/sites", json={"name": "HQ"})).json()

    body = {"customer_id": customer["id"], "service_id": service["id"], "answers": {"tank_count": 1}}
    res = await admin.post(f"{API}/service-requests", json={**body, "site_id": other_site["id"]})
    assert res.status_code == 422 and res.json()["details"]["errors"][0]["field"] == "site_id"
    res = await admin.post(f"{API}/service-requests", json={**body, "answers": {}})
    assert res.status_code == 422 and res.json()["code"] == "FORM_INVALID"

    created = await _request(
        admin, customer, service, site_id=site["id"], priority="urgent", channel="phone", notes="Call first"
    )
    assert created["status"] == "new" and created["priority"] == "urgent" and created["channel"] == "phone"
    assert created["site"]["name"] == "Home" and created["created_by_name"] == "Super Admin"
    assert created["service"]["short_name"] == {"en": "Tank cleaning", "am": None}
    assert created["form_version"] == 1 and created["notes"] == "Call first"
    assert "service_request.create" in (await db.scalars(select(AuditLog.action))).all()

    await admin.post(f"{API}/services/{service['id']}/deactivate")
    res = await admin.post(f"{API}/service-requests", json=body)
    assert res.status_code == 409 and res.json()["code"] == "SERVICE_INACTIVE"


async def test_list_filters_and_counts(admin) -> None:
    service = await _service(admin)
    sara = await _customer(admin)
    hotel = await _customer(admin, name="Ghion Hotel", type="business", phone="0933000000")
    me = await _admin_id(admin)
    first = await _request(admin, sara, service)
    second = await _request(admin, hotel, service, assigned_to=me)
    third = await _request(admin, hotel, service)
    await admin.post(
        f"{API}/service-requests/{third['id']}/status",
        json={"status": "scheduled", "scheduled_date": "2027-02-01"},
    )

    async def numbers(**params) -> list[str]:
        res = await admin.get(f"{API}/service-requests", params=params)
        assert res.status_code == 200, res.text
        return [i["number"] for i in res.json()["items"]]

    assert await numbers() == [third["number"], second["number"], first["number"]]  # newest first
    assert await numbers(status="scheduled") == [third["number"]]
    assert await numbers(q=first["number"].lower()) == [first["number"]]
    assert await numbers(q="ghion") == [third["number"], second["number"]]
    assert await numbers(q=sara["code"]) == [first["number"]]
    assert await numbers(q="0922000000"[1:]) == [first["number"]]
    assert await numbers(mine="true") == [second["number"]]
    assert await numbers(assigned_to=me) == [second["number"]]
    assert await numbers(assigned_to="none") == [third["number"], first["number"]]
    assert await numbers(customer_id=sara["id"]) == [first["number"]]
    assert await numbers(service_id=service["id"], page_size=1) == [third["number"]]
    assert (await admin.get(f"{API}/service-requests", params={"assigned_to": "x"})).status_code == 422

    item = (await admin.get(f"{API}/service-requests", params={"mine": "true"})).json()["items"][0]
    assert item["assigned"] == {"id": me, "name": "Super Admin"}
    assert item["customer"]["code"] == hotel["code"] and item["service"]["code"] == "tank-cleaning"

    counts = (await admin.get(f"{API}/service-requests/counts")).json()
    assert counts == {"new": 2, "scheduled": 1, "completed": 0, "cancelled": 0}
    mine = (await admin.get(f"{API}/service-requests/counts", params={"mine": "true"})).json()
    assert mine == {"new": 1, "scheduled": 0, "completed": 0, "cancelled": 0}


# --- status --------------------------------------------------------------------------------------------


async def test_status_moves(admin, db) -> None:
    service = await _service(admin)
    customer = await _customer(admin)
    req = await _request(admin, customer, service)
    url = f"{API}/service-requests/{req['id']}/status"

    async def move(status: str, **extra):
        return await admin.post(url, json={"status": status, **extra})

    res = await move("completed")
    assert res.status_code == 409 and res.json()["code"] == "INVALID_STATUS_CHANGE"
    assert res.json()["details"] == {"from": "new", "to": "completed", "allowed": ["scheduled", "cancelled"]}
    res = await move("scheduled")
    assert res.status_code == 422 and res.json()["details"]["errors"][0]["field"] == "scheduled_date"

    day = date.today() + timedelta(days=3)
    res = await move("scheduled", scheduled_date=day.isoformat())
    assert res.status_code == 200 and res.json()["scheduled_date"] == day.isoformat()
    later = day + timedelta(days=2)
    res = await move("scheduled", scheduled_date=later.isoformat(), note="Customer asked")
    assert res.status_code == 200 and res.json()["scheduled_date"] == later.isoformat()
    res = await move("new")  # unschedule
    assert res.json()["status"] == "new" and res.json()["scheduled_date"] is None

    res = await move("cancelled", note="   ")
    assert res.status_code == 422 and res.json()["details"]["errors"][0]["field"] == "note"
    res = await move("cancelled", note="Customer travelled")
    assert res.json()["status"] == "cancelled" and res.json()["cancel_reason"] == "Customer travelled"
    res = await move("scheduled", scheduled_date=day.isoformat())
    assert res.status_code == 409 and res.json()["details"]["allowed"] == ["new"]
    res = await move("new")  # reopen
    assert res.json()["status"] == "new" and res.json()["cancel_reason"] is None

    await move("scheduled", scheduled_date=day.isoformat())
    res = await move("completed")
    assert res.status_code == 200 and res.json()["completed_at"] is not None
    for target in ("new", "scheduled", "cancelled", "completed"):
        res = await move(target, note="x", scheduled_date=day.isoformat())
        assert res.status_code == 409
        assert res.json()["message"] == "A completed request cannot change status"
        assert res.json()["details"]["allowed"] == []

    events = (await admin.get(f"{API}/service-requests/{req['id']}/timeline")).json()
    moves = [(e["from_status"], e["to_status"]) for e in events if e["kind"] == "status"]
    assert moves == [
        ("new", "scheduled"),
        ("scheduled", "scheduled"),
        ("scheduled", "new"),
        ("new", "cancelled"),
        ("cancelled", "new"),
        ("new", "scheduled"),
        ("scheduled", "completed"),
    ]
    assert events[2]["note"] == "Customer asked"
    assert events[2]["data"]["previous_scheduled_date"] == day.isoformat()
    actions = (await db.scalars(select(AuditLog.action))).all()
    assert actions.count("service_request.status") == 7


async def test_scheduled_can_be_cancelled(admin) -> None:
    service = await _service(admin)
    req = await _request(admin, await _customer(admin), service)
    url = f"{API}/service-requests/{req['id']}/status"
    await admin.post(url, json={"status": "scheduled", "scheduled_date": "2027-03-01"})
    res = await admin.post(url, json={"status": "cancelled", "note": "No access"})
    assert res.status_code == 200 and res.json()["status"] == "cancelled"


# --- assign, notes, timeline, edits --------------------------------------------------------------------


async def test_assign_and_unassign(admin, db) -> None:
    service = await _service(admin)
    req = await _request(admin, await _customer(admin), service)
    tech = await _staff_with(admin, "tech@example.com", ["arki.requests.service-request.read"])
    portal = await _staff_with(admin, "portal@example.com", [], user_type="customer")
    url = f"{API}/service-requests/{req['id']}/assign"

    pickers = (await admin.get(f"{API}/service-requests/assignees")).json()
    assert [p["name"] for p in pickers] == ["Kebede Tech", "Super Admin"]

    res = await admin.post(url, json={"user_id": portal["id"]})
    assert res.status_code == 422 and res.json()["details"]["errors"][0]["field"] == "user_id"
    res = await admin.post(url, json={"user_id": tech["id"]})
    assert res.status_code == 200 and res.json()["assigned"] == {"id": tech["id"], "name": "Kebede Tech"}
    res = await admin.post(url, json={"user_id": None})
    assert res.status_code == 200 and res.json()["assigned"] is None

    events = [e for e in (await admin.get(f"{API}/service-requests/{req['id']}/timeline")).json()]
    assigned = [e["data"] for e in events if e["kind"] == "assigned"]
    assert assigned[0]["user_id"] == tech["id"] and assigned[0]["name"] == "Kebede Tech"
    assert assigned[1]["user_id"] is None and assigned[1]["previous_name"] == "Kebede Tech"
    assert (await db.scalars(select(AuditLog.action))).all().count("service_request.assign") == 2

    res = await admin.post(
        f"{API}/service-requests",
        json={
            "customer_id": req["customer"]["id"],
            "service_id": service["id"],
            "answers": {"tank_count": 1},
            "assigned_to": portal["id"],
        },
    )
    assert res.status_code == 422 and res.json()["details"]["errors"][0]["field"] == "assigned_to"


async def test_notes_and_timeline(admin, db) -> None:
    service = await _service(admin)
    req = await _request(admin, await _customer(admin), service)
    url = f"{API}/service-requests/{req['id']}"
    res = await admin.post(f"{url}/notes", json={"note": "Called, no answer"})
    assert res.status_code == 201
    note = res.json()
    assert (
        note["kind"] == "note" and note["actor_name"] == "Super Admin" and note["note"] == "Called, no answer"
    )
    assert (await admin.post(f"{url}/notes", json={"note": ""})).status_code == 422
    await admin.post(f"{url}/status", json={"status": "scheduled", "scheduled_date": "2027-03-01"})
    await admin.post(f"{url}/notes", json={"note": "Team confirmed"})

    events = (await admin.get(f"{url}/timeline")).json()
    assert [e["kind"] for e in events] == ["created", "note", "status", "note"]
    assert all(e["actor_name"] == "Super Admin" for e in events)
    assert [e["at"] for e in events] == sorted(e["at"] for e in events)
    assert "service_request.note" in (await db.scalars(select(AuditLog.action))).all()
    assert (await admin.get(f"{API}/service-requests/{'0' * 32}/timeline")).status_code == 404


async def test_update_and_closed(admin, db) -> None:
    service = await _service(admin)
    customer = await _customer(admin)
    site = (await admin.post(f"{API}/customers/{customer['id']}/sites", json={"name": "Home"})).json()
    req = await _request(admin, customer, service)
    url = f"{API}/service-requests/{req['id']}"

    # a new form version does not change which version this request is checked against
    new_form = {"fields": [{"key": "litres", "type": "number", "label": {"en": "Litres"}, "required": True}]}
    await admin.put(f"{API}/services/{service['id']}/form-schema", json=new_form)
    res = await admin.put(
        url,
        json={
            "site_id": site["id"],
            "priority": "urgent",
            "notes": "Gate code 12",
            "answers": {"tank_count": 3},
        },
    )
    assert res.status_code == 200, res.text
    out = res.json()
    assert (
        out["site"]["id"] == site["id"]
        and out["priority"] == "urgent"
        and out["answers"] == {"tank_count": 3}
    )
    assert out["form_version"] == 1 and out["form"]["fields"][0]["key"] == "tank_count"
    res = await admin.put(url, json={"answers": {"litres": 5}})
    assert res.status_code == 422 and res.json()["code"] == "FORM_INVALID"
    res = await admin.put(url, json={"notes": None})
    assert res.json()["notes"] is None

    events = (await admin.get(f"{url}/timeline")).json()
    updated = [e["data"]["fields"] for e in events if e["kind"] == "updated"]
    assert updated == [["site_id", "priority", "notes", "answers"], ["notes"]]

    await admin.post(f"{url}/status", json={"status": "cancelled", "note": "Duplicate"})
    res = await admin.put(url, json={"priority": "normal"})
    assert res.status_code == 409 and res.json()["code"] == "REQUEST_CLOSED"
    assert (await db.scalars(select(AuditLog.action))).all().count("service_request.update") == 2


async def test_update_keeps_site_that_moved_in_a_merge(admin, db) -> None:
    """After a customer merge the site belongs to the merge target but the request keeps the old customer:
    sending the same site again (the edit drawer always does) must not block other changes."""
    service = await _service(admin)
    customer = await _customer(admin)
    other = await _customer(admin, name="Merge Target", phone="0933445566")
    site = (await admin.post(f"{API}/customers/{customer['id']}/sites", json={"name": "Home"})).json()
    req = await _request(admin, customer, service, site_id=site["id"])
    moved = await db.get(Site, UUID(site["id"]))
    moved.customer_id = UUID(other["id"])
    await db.commit()

    url = f"{API}/service-requests/{req['id']}"
    res = await admin.put(url, json={"site_id": site["id"], "priority": "urgent"})
    assert res.status_code == 200, res.text
    assert res.json()["priority"] == "urgent"
    # choosing a site of another customer is still refused
    third = (await admin.post(f"{API}/customers/{other['id']}/sites", json={"name": "HQ"})).json()
    res = await admin.put(url, json={"site_id": third["id"]})
    assert res.status_code == 422 and res.json()["details"]["errors"][0]["field"] == "site_id"


# --- permissions ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["", "/counts"])
async def test_requests_need_login(client, path) -> None:
    res = await client.get(f"{API}/service-requests{path}")
    assert res.status_code == 401


async def test_requests_permissions(admin) -> None:
    service = await _service(admin)
    customer = await _customer(admin)
    req = await _request(admin, customer, service)
    me = await _admin_id(admin)
    await _staff_with(admin, "cs@example.com", ["arki.customers.customer.read"])
    async with make_client() as staff:
        await login(staff, "cs@example.com", STAFF_PASSWORD)
        url = f"{API}/service-requests/{req['id']}"
        checks = [
            (staff.get(f"{API}/service-requests"), "read"),
            (staff.get(f"{API}/service-requests/counts"), "read"),
            (staff.get(f"{API}/service-requests/assignees"), "assign"),
            (staff.get(url), "read"),
            (staff.get(f"{url}/timeline"), "read"),
            (staff.post(f"{API}/service-requests", json={}), "create"),
            (staff.put(url, json={}), "update"),
            (staff.post(f"{url}/status", json={"status": "cancelled"}), "update"),
            (staff.post(f"{url}/notes", json={"note": "x"}), "update"),
            (staff.post(f"{url}/assign", json={"user_id": None}), "assign"),
        ]
        for call, action in checks:
            res = await call
            assert res.status_code == 403, action
            assert res.json()["details"]["permission"] == f"arki.requests.service-request.{action}"

    await _staff_with(
        admin,
        "desk@example.com",
        ["arki.requests.service-request.read", "arki.requests.service-request.create"],
    )
    async with make_client() as desk:
        await login(desk, "desk@example.com", STAFF_PASSWORD)
        body = {"customer_id": customer["id"], "service_id": service["id"], "answers": {"tank_count": 1}}
        res = await desk.post(f"{API}/service-requests", json={**body, "assigned_to": me})
        assert res.status_code == 403
        assert res.json()["details"]["permission"] == "arki.requests.service-request.assign"
        assert (await desk.post(f"{API}/service-requests", json=body)).status_code == 201
        assert (await desk.get(f"{API}/service-requests")).json()["total"] == 2
