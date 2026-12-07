"""Services: booking-form format and answer checking, catalogue CRUD, form versions, prices, public API."""

from datetime import timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.core.errors import AppError
from app.core.models import AuditLog
from app.core.time import today_local
from app.modules.services import service as services_service
from app.modules.services.forms import FormSchemaDef, validate_answers
from tests.conftest import API, login, make_client

STAFF_PASSWORD = "StaffPass123"

FORM = {
    "fields": [
        {
            "key": "asset_type",
            "type": "select",
            "label": {"en": "What needs cleaning?"},
            "required": True,
            "options": [
                {"value": "overhead_tank", "label": {"en": "Overhead tank"}},
                {"value": "reservoir", "label": {"en": "Reservoir"}},
            ],
        },
        {
            "key": "tank_count",
            "type": "number",
            "label": {"en": "Tanks"},
            "required": True,
            "min": 1,
            "max": 10,
        },
        {"key": "preferred_date", "type": "date", "label": {"en": "Preferred date"}},
        {"key": "phone", "type": "phone", "label": {"en": "Phone"}},
        {"key": "agree", "type": "checkbox", "label": {"en": "I agree"}, "required": True},
        {"key": "notes", "type": "textarea", "label": {"en": "Notes"}, "max": 20},
    ]
}

SERVICE = {
    "code": "tank-cleaning",
    "category": "cleaning",
    "name": {"en": "Water tank cleaning", "am": "የውሃ ታንከር ጽዳት"},
    "short_name": {"en": "Tank cleaning"},
    "provides": [{"en": "Mechanical cleaning"}],
    "is_recurring": True,
    "default_interval_days": 180,
}


def _price(**overrides) -> dict:
    return {
        "name": {"en": "Overhead tank up to 5 m³"},
        "unit": "tank",
        "unit_price": "2500.00",
        "valid_from": today_local().isoformat(),
        **overrides,
    }


async def _create_service(admin, **overrides) -> dict:
    res = await admin.post(f"{API}/services", json={**SERVICE, **overrides})
    assert res.status_code == 201, res.text
    return res.json()


# --- form format ---------------------------------------------------------------------------------------


def test_form_definition_rules() -> None:
    FormSchemaDef.model_validate(FORM)
    bad_cases = [
        {"fields": []},  # at least one field
        {"fields": [FORM["fields"][1], FORM["fields"][1]]},  # duplicate key
        {"fields": [{"key": "x", "type": "select", "label": {"en": "X"}}]},  # select without options
        {"fields": [{**FORM["fields"][1], "options": FORM["fields"][0]["options"]}]},  # options on number
        {"fields": [{**FORM["fields"][1], "min": 5, "max": 1}]},  # min > max
        {"fields": [{**FORM["fields"][1], "key": "Bad Key"}]},  # key format
    ]
    for case in bad_cases:
        with pytest.raises(ValidationError):
            FormSchemaDef.model_validate(case)


def test_valid_answers_are_cleaned() -> None:
    form = FormSchemaDef.model_validate(FORM)
    cleaned = validate_answers(
        form,
        {"asset_type": "reservoir", "tank_count": 2, "agree": True, "notes": "  gate code 12  ", "phone": ""},
    )
    assert cleaned == {"asset_type": "reservoir", "tank_count": 2, "agree": True, "notes": "gate code 12"}


def test_invalid_answers_list_every_problem() -> None:
    form = FormSchemaDef.model_validate(FORM)
    with pytest.raises(AppError) as exc:
        validate_answers(
            form,
            {
                "asset_type": "pipeline",  # not an option
                "tank_count": 11,  # above max
                "preferred_date": "2026-02-30",  # not a real date
                "phone": "12ab",
                "agree": False,  # required checkbox must be ticked
                "notes": "x" * 21,  # longer than max
                "colour": "blue",  # unknown field
            },
        )
    assert exc.value.code == "FORM_INVALID"
    assert exc.value.status_code == 422
    fields = {e["field"] for e in exc.value.details["errors"]}
    assert fields == {"asset_type", "tank_count", "preferred_date", "phone", "agree", "notes", "colour"}


def test_missing_required_and_wrong_types() -> None:
    form = FormSchemaDef.model_validate(FORM)
    with pytest.raises(AppError) as exc:
        validate_answers(form, {"tank_count": True, "agree": "yes"})
    errors = {e["field"]: e["message"] for e in exc.value.details["errors"]}
    assert errors == {
        "asset_type": "Required",
        "tank_count": "Must be a number",  # booleans are not numbers
        "agree": "Must be true or false",
    }


# --- services CRUD -------------------------------------------------------------------------------------


async def test_service_crud_and_audit(admin, db) -> None:
    created = await _create_service(admin)
    assert created["code"] == "tank-cleaning"
    assert created["name"] == {"en": "Water tank cleaning", "am": "የውሃ ታንከር ጽዳት"}
    assert created["form_version"] is None
    assert created["is_active"] is True

    dup = await admin.post(f"{API}/services", json=SERVICE)
    assert dup.status_code == 409 and dup.json()["code"] == "SERVICE_CODE_EXISTS"

    sid = created["id"]
    res = await admin.put(f"{API}/services/{sid}", json={"display_order": 5, "name": None, "summary": None})
    assert res.status_code == 200, res.text
    assert res.json()["display_order"] == 5
    assert res.json()["name"]["en"] == "Water tank cleaning"  # null on a required field = no change

    res = await admin.put(f"{API}/services/{sid}", json={"default_interval_days": None})
    assert res.status_code == 422  # a recurring service needs an interval

    listing = (await admin.get(f"{API}/services", params={"q": "tank"})).json()
    assert listing["total"] == 1
    # the short name (shown in the console list) is searched too
    await admin.put(f"{API}/services/{sid}", json={"short_name": {"en": "Hygiene check"}})
    assert (await admin.get(f"{API}/services", params={"q": "hygiene"})).json()["total"] == 1
    assert (await admin.get(f"{API}/services", params={"q": "nothing-like-this"})).json()["total"] == 0

    res = await admin.post(f"{API}/services/{sid}/deactivate")
    assert res.json()["is_active"] is False
    assert (await admin.get(f"{API}/services", params={"is_active": True})).json()["total"] == 0

    actions = set((await db.scalars(select(AuditLog.action))).all())
    assert {"service.create", "service.update", "service.deactivate"} <= actions


async def test_service_input_validation(admin) -> None:
    res = await admin.post(f"{API}/services", json={**SERVICE, "code": "Tank Cleaning"})
    assert res.status_code == 422
    res = await admin.post(f"{API}/services", json={**SERVICE, "default_interval_days": None})
    assert res.status_code == 422  # recurring without interval
    res = await admin.post(f"{API}/services", json={**SERVICE, "category": "plumbing"})
    assert res.status_code == 422


async def test_services_need_permissions(admin) -> None:
    role = (
        await admin.post(
            f"{API}/roles",
            json={"name": "Catalogue viewer", "permission_keys": ["arki.services.service.read"]},
        )
    ).json()
    res = await admin.post(
        f"{API}/users",
        json={
            "first_name": "Sara",
            "last_name": "Tesfaye",
            "email": "viewer@example.com",
            "password": STAFF_PASSWORD,
            "role_ids": [role["id"]],
        },
    )
    assert res.status_code == 201, res.text
    created = await _create_service(admin)
    async with make_client() as c:
        await login(c, "viewer@example.com", STAFF_PASSWORD)
        assert (await c.get(f"{API}/services")).status_code == 200
        denied = await c.post(f"{API}/services", json={**SERVICE, "code": "other"})
        assert denied.status_code == 403
        assert denied.json()["details"]["permission"] == "arki.services.service.create"
        denied = await c.put(f"{API}/services/{created['id']}/form-schema", json=FORM)
        assert denied.json()["details"]["permission"] == "arki.services.form-schema.update"
        denied = await c.post(f"{API}/services/{created['id']}/price-items", json=_price())
        assert denied.json()["details"]["permission"] == "arki.services.price-list.update"
    async with make_client() as anonymous:
        assert (await anonymous.get(f"{API}/services")).status_code == 401


# --- form versions -------------------------------------------------------------------------------------


async def test_saving_a_form_adds_a_version(admin) -> None:
    sid = (await _create_service(admin))["id"]
    assert (await admin.get(f"{API}/services/{sid}/form-schema")).status_code == 404

    first = await admin.put(f"{API}/services/{sid}/form-schema", json=FORM)
    assert first.status_code == 200, first.text
    assert first.json()["version"] == 1 and first.json()["is_current"] is True

    smaller = {"fields": FORM["fields"][:2]}
    second = (await admin.put(f"{API}/services/{sid}/form-schema", json=smaller)).json()
    assert second["version"] == 2
    assert len(second["schema"]["fields"]) == 2

    current = (await admin.get(f"{API}/services/{sid}/form-schema")).json()
    assert current["version"] == 2
    versions = (await admin.get(f"{API}/services/{sid}/form-schema/versions")).json()
    assert [(v["version"], v["is_current"]) for v in versions] == [(2, True), (1, False)]
    assert len(versions[1]["schema"]["fields"]) == len(FORM["fields"])  # old version kept as it was

    assert (await admin.get(f"{API}/services/{sid}")).json()["form_version"] == 2

    bad = await admin.put(f"{API}/services/{sid}/form-schema", json={"fields": []})
    assert bad.status_code == 422


# --- prices --------------------------------------------------------------------------------------------


async def test_price_items(admin) -> None:
    sid = (await _create_service(admin))["id"]
    res = await admin.post(f"{API}/services/{sid}/price-items", json=_price())
    assert res.status_code == 201, res.text
    price = res.json()
    assert price["unit_price"] == "2500.00"  # money is sent as a string
    assert price["vat_rate"] == "15.00"
    assert price["price_with_vat"] == "2875.00"
    assert price["is_current"] is True

    tomorrow = (today_local() + timedelta(days=1)).isoformat()
    future = (await admin.post(f"{API}/services/{sid}/price-items", json=_price(valid_from=tomorrow))).json()
    assert future["is_current"] is False

    bad = await admin.post(
        f"{API}/services/{sid}/price-items",
        json=_price(valid_to=(today_local() - timedelta(days=1)).isoformat()),
    )
    assert bad.status_code == 422  # ends before it starts
    assert (
        await admin.post(f"{API}/services/{sid}/price-items", json=_price(unit_price="-1"))
    ).status_code == 422
    assert (
        await admin.post(f"{API}/services/{sid}/price-items", json=_price(unit="bucket"))
    ).status_code == 422

    updated = await admin.put(
        f"{API}/services/{sid}/price-items/{price['id']}", json={"unit_price": "3000.10"}
    )
    assert updated.json()["price_with_vat"] == "3450.12"  # 3450.115 rounded half up

    res = await admin.delete(f"{API}/services/{sid}/price-items/{price['id']}")
    assert res.status_code == 204
    items = (await admin.get(f"{API}/services/{sid}/price-items")).json()
    assert {(i["id"], i["is_active"]) for i in items} == {(price["id"], False), (future["id"], True)}


def test_vat_rounding() -> None:
    class Item:
        unit_price = Decimal("99.99")
        vat_rate = Decimal("15.00")

    assert services_service.price_with_vat(Item()) == Decimal("114.99")  # 114.9885


# --- public catalogue ----------------------------------------------------------------------------------


async def test_public_catalogue_shows_active_services_with_form_and_current_prices(admin) -> None:
    sid = (await _create_service(admin))["id"]
    hidden = (await _create_service(admin, code="hidden-service", display_order=9))["id"]
    await admin.post(f"{API}/services/{hidden}/deactivate")
    await admin.put(f"{API}/services/{sid}/form-schema", json=FORM)
    await admin.post(f"{API}/services/{sid}/price-items", json=_price())
    future = (today_local() + timedelta(days=30)).isoformat()
    await admin.post(f"{API}/services/{sid}/price-items", json=_price(valid_from=future, unit_price="9999"))

    async with make_client() as anonymous:
        res = await anonymous.get(f"{API}/public/services")
        assert res.status_code == 200
        catalogue = res.json()
        assert [s["code"] for s in catalogue] == ["tank-cleaning"]
        item = catalogue[0]
        assert "id" not in item
        assert item["form_version"] == 1
        assert item["form"]["fields"][0]["key"] == "asset_type"
        assert [p["unit_price"] for p in item["prices"]] == ["2500.00"]

        one = await anonymous.get(f"{API}/public/services/tank-cleaning")
        assert one.status_code == 200 and one.json()["code"] == "tank-cleaning"
        assert (await anonymous.get(f"{API}/public/services/hidden-service")).status_code == 404
        assert (await anonymous.get(f"{API}/public/services/nope")).status_code == 404


async def test_seed_services_is_idempotent(db) -> None:
    first = await services_service.seed_services(db)
    assert (first.created, first.skipped) == (4, 0)
    second = await services_service.seed_services(db)
    assert (second.created, second.skipped) == (0, 4)
    catalogue = await services_service.public_catalogue(db)
    assert [s.code for s in catalogue] == [
        "cleaning-disinfection",
        "water-quality",
        "consultancy",
        "facility-management",
    ]
    assert all(s.form_version == 1 for s in catalogue)
