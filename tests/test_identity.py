"""Identity: login, lockout, sessions, refresh rotation, permissions, users, roles, guards, audit."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select

from app.core.config import settings
from app.core.models import AuditLog
from app.core.time import utcnow
from app.modules.identity import service
from app.modules.identity.models import AuthSession, Permission, UserAuth
from tests.conftest import ADMIN_EMAIL, ADMIN_PASSWORD, API, login, make_client

STAFF_PASSWORD = "StaffPass123"


async def _create_role(admin, name: str, keys: list[str]) -> dict:
    res = await admin.post(f"{API}/roles", json={"name": name, "permission_keys": keys})
    assert res.status_code == 201, res.text
    return res.json()


async def _create_user(admin, email: str, role_ids: list[str] | None = None) -> dict:
    res = await admin.post(
        f"{API}/users",
        json={
            "first_name": "Sara",
            "last_name": "Tesfaye",
            "email": email,
            "password": STAFF_PASSWORD,
            "role_ids": role_ids or [],
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


# --- login -------------------------------------------------------------------------------------------


async def test_login_sets_cookies_and_me_returns_permissions(admin) -> None:
    assert admin.cookies.get("arkiAccessToken")
    me = (await admin.get(f"{API}/me")).json()
    assert me["email"] == ADMIN_EMAIL
    assert [r["name"] for r in me["roles"]] == ["Super Admin"]
    assert "arki.identity.user.create" in me["permissions"]
    perms = (await admin.get(f"{API}/me/permissions")).json()
    assert perms == me["permissions"]


async def test_login_is_case_insensitive_for_email(admin) -> None:
    async with make_client() as c:
        body = await login(c, ADMIN_EMAIL.upper(), ADMIN_PASSWORD)
        assert body["result"] == "success"
        assert body["password_change_required"] is False


async def test_wrong_password_and_unknown_user_look_the_same(admin) -> None:
    async with make_client() as c:
        wrong = await c.post(f"{API}/public/auth/login", json={"login": ADMIN_EMAIL, "password": "nope"})
        unknown = await c.post(
            f"{API}/public/auth/login", json={"login": "x@example.com", "password": "nope"}
        )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["code"] == unknown.json()["code"] == "INVALID_CREDENTIALS"


async def test_five_wrong_passwords_lock_the_account(admin) -> None:
    async with make_client() as c:
        codes = [
            (await c.post(f"{API}/public/auth/login", json={"login": ADMIN_EMAIL, "password": "bad"})).json()[
                "code"
            ]
            for _ in range(5)
        ]
        assert codes == ["INVALID_CREDENTIALS"] * 4 + ["ACCOUNT_LOCKED"]
        locked = await c.post(
            f"{API}/public/auth/login", json={"login": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
        )
        assert locked.status_code == 423
        assert "locked_until" in locked.json()["details"]
        history = (await admin.get(f"{API}/me/login-history")).json()
        assert history["total"] >= 7
        assert {"success", "invalid_credentials", "locked"} <= {h["reason"] for h in history["items"]}


async def test_validation_errors_use_the_standard_shape(client) -> None:
    res = await client.post(f"{API}/public/auth/login", json={"login": "a"})
    assert res.status_code == 422
    body = res.json()
    assert body["code"] == "VALIDATION_ERROR"
    assert {e["field"] for e in body["details"]["errors"]} >= {"body.login", "body.password"}


# --- refresh / logout / sessions -----------------------------------------------------------------------


async def test_refresh_rotates_and_reuse_ends_the_session(admin, monkeypatch) -> None:
    monkeypatch.setattr(settings, "refresh_reuse_grace_seconds", 0)
    old_refresh = admin.cookies.get("arkiRefreshToken", path="/api/v1/public/auth")
    res = await admin.post(f"{API}/public/auth/refresh")
    assert res.status_code == 200, res.text
    new_refresh = admin.cookies.get("arkiRefreshToken", path="/api/v1/public/auth")
    assert new_refresh and new_refresh != old_refresh

    async with make_client() as thief:
        thief.cookies.set("arkiRefreshToken", old_refresh, path="/api/v1/public/auth")
        stolen = await thief.post(f"{API}/public/auth/refresh")
    assert stolen.status_code == 401
    assert stolen.json()["code"] == "SESSION_EXPIRED"
    # The whole session was revoked, so the real user is logged out too.
    assert (await admin.get(f"{API}/me")).status_code == 401


async def test_idle_session_cannot_refresh(admin, db) -> None:
    session = (await db.scalars(select(AuthSession))).one()
    session.last_seen_at = utcnow() - timedelta(minutes=settings.session_idle_minutes + 1)
    await db.commit()
    res = await admin.post(f"{API}/public/auth/refresh")
    assert res.status_code == 401
    assert (await admin.get(f"{API}/me")).status_code == 401


async def test_failed_refresh_clears_cookies(client) -> None:
    client.cookies.set("arkiRefreshToken", "not-a-real-token", path="/api/v1/public/auth")
    res = await client.post(f"{API}/public/auth/refresh")
    assert res.status_code == 401
    assert res.json()["code"] == "SESSION_EXPIRED"
    cleared = res.headers.get_list("set-cookie")
    assert any(c.startswith("arkiAccessToken=") and "Max-Age=0" in c for c in cleared)
    assert any(c.startswith("arkiRefreshToken=") and "Max-Age=0" in c for c in cleared)


async def test_logout_ends_the_session(admin) -> None:
    assert (await admin.post(f"{API}/public/auth/logout")).status_code == 204
    assert (await admin.get(f"{API}/me")).status_code == 401
    assert (await admin.post(f"{API}/public/auth/refresh")).status_code == 401


async def test_list_and_revoke_other_sessions(admin) -> None:
    async with make_client() as phone:
        await login(phone, ADMIN_EMAIL, ADMIN_PASSWORD, remember_device=True)
        sessions = (await admin.get(f"{API}/me/security/sessions")).json()
        assert len(sessions) == 2
        assert sum(s["is_current"] for s in sessions) == 1
        res = await admin.post(f"{API}/me/security/sessions/revoke-all-others")
        assert res.json() == {"revoked": 1}
        assert (await phone.get(f"{API}/me")).status_code == 401
    assert (await admin.get(f"{API}/me")).status_code == 200


# --- permissions ---------------------------------------------------------------------------------------


async def test_user_without_permission_gets_403(admin) -> None:
    await _create_user(admin, "norole@example.com")
    async with make_client() as c:
        body = await login(c, "norole@example.com", STAFF_PASSWORD)
        assert body["password_change_required"] is True
        assert body["user"]["permissions"] == []
        res = await c.get(f"{API}/users")
        assert res.status_code == 403
        assert res.json()["code"] == "PERMISSION_DENIED"
        assert res.json()["details"]["permission"] == "arki.identity.user.read"


async def test_role_grants_exactly_its_permissions(admin) -> None:
    role = await _create_role(admin, "Customer Service", ["arki.identity.user.read"])
    await _create_user(admin, "cs@example.com", [role["id"]])
    async with make_client() as c:
        await login(c, "cs@example.com", STAFF_PASSWORD)
        assert (await c.get(f"{API}/users")).status_code == 200
        assert (await c.get(f"{API}/roles")).status_code == 403


async def test_cannot_grant_permissions_you_do_not_have(admin) -> None:
    role = await _create_role(admin, "Role Manager", ["arki.identity.role.create", "arki.identity.role.read"])
    await _create_user(admin, "rm@example.com", [role["id"]])
    async with make_client() as c:
        await login(c, "rm@example.com", STAFF_PASSWORD)
        ok = await c.post(
            f"{API}/roles", json={"name": "Reader", "permission_keys": ["arki.identity.role.read"]}
        )
        assert ok.status_code == 201
        bad = await c.post(
            f"{API}/roles", json={"name": "Boss", "permission_keys": ["arki.identity.user.delete"]}
        )
        assert bad.status_code == 403
        assert bad.json()["code"] == "PRIVILEGE_ESCALATION"


async def test_unknown_permission_key_is_rejected(admin) -> None:
    res = await admin.post(
        f"{API}/roles", json={"name": "X role", "permission_keys": ["arki.nope.thing.read"]}
    )
    assert res.status_code == 422
    assert res.json()["code"] == "UNKNOWN_PERMISSION"


async def test_expired_role_assignment_grants_nothing(admin, db) -> None:
    from uuid import UUID

    from app.modules.identity.models import UserRole

    role = await _create_role(admin, "Temp", ["arki.identity.user.read"])
    user = await _create_user(admin, "temp@example.com", [role["id"]])
    link = (await db.scalars(select(UserRole).where(UserRole.role_id == UUID(role["id"])))).one()
    link.expires_at = utcnow() - timedelta(minutes=1)
    await db.commit()
    async with make_client() as c:
        body = await login(c, "temp@example.com", STAFF_PASSWORD)
        assert body["user"]["permissions"] == []
        assert body["user"]["roles"] == []  # an expired role is not shown either
    assert user["id"]


async def test_deprecated_permission_stops_granting(admin, db, monkeypatch) -> None:
    keys = service.load_seed_keys()
    monkeypatch.setattr(
        service, "load_seed_keys", lambda: [k for k in keys if k != "arki.identity.user.read"]
    )
    result = await service.sync_permissions(db)
    assert result["deprecated"] == 1
    perm = await db.scalar(select(Permission).where(Permission.key == "arki.identity.user.read"))
    assert perm.is_deprecated
    assert (await admin.get(f"{API}/users")).status_code == 403
    # Restoring the key un-deprecates it.
    monkeypatch.setattr(service, "load_seed_keys", lambda: keys)
    await service.sync_permissions(db)
    assert (await admin.get(f"{API}/users")).status_code == 200


async def test_sync_permissions_is_idempotent(db) -> None:
    first = await service.sync_permissions(db)
    second = await service.sync_permissions(db)
    assert first["added"] == first["total"] > 40
    assert second == {"total": first["total"], "added": 0, "deprecated": 0}


# --- users ---------------------------------------------------------------------------------------------


async def test_user_crud_and_search(admin) -> None:
    user = await _create_user(admin, "Hana@Example.com")
    assert user["email"] == "hana@example.com"
    assert user["must_change_password"] is True

    dup = await admin.post(
        f"{API}/users",
        json={"first_name": "A", "last_name": "B", "email": "hana@example.com", "password": STAFF_PASSWORD},
    )
    assert dup.status_code == 409 and dup.json()["code"] == "USER_EXISTS"

    res = await admin.put(f"{API}/users/{user['id']}", json={"phone": "+251911223344", "language": "am"})
    assert res.status_code == 200 and res.json()["language"] == "am"

    found = (await admin.get(f"{API}/users", params={"q": "2233"})).json()
    assert found["total"] == 1 and found["items"][0]["id"] == user["id"]
    page = (await admin.get(f"{API}/users", params={"page_size": 1})).json()
    assert page["total"] == 2 and len(page["items"]) == 1

    assert (await admin.delete(f"{API}/users/{user['id']}")).status_code == 204
    assert (await admin.get(f"{API}/users/{user['id']}")).status_code == 404
    # The email is free again after soft delete.
    await _create_user(admin, "hana@example.com")


async def test_email_or_phone_required(admin) -> None:
    res = await admin.post(
        f"{API}/users", json={"first_name": "A", "last_name": "B", "password": STAFF_PASSWORD}
    )
    assert res.status_code == 422


async def test_deactivate_logs_user_out_and_blocks_login(admin) -> None:
    user = await _create_user(admin, "leaver@example.com")
    async with make_client() as c:
        await login(c, "leaver@example.com", STAFF_PASSWORD)
        assert (await admin.post(f"{API}/users/{user['id']}/deactivate")).status_code == 200
        assert (await c.get(f"{API}/me")).status_code == 401
        res = await c.post(
            f"{API}/public/auth/login", json={"login": "leaver@example.com", "password": STAFF_PASSWORD}
        )
        assert res.status_code == 403 and res.json()["code"] == "ACCOUNT_INACTIVE"
    assert (await admin.post(f"{API}/users/{user['id']}/activate")).status_code == 200


async def test_admin_cannot_lock_themselves_out(admin) -> None:
    me = (await admin.get(f"{API}/me")).json()
    res = await admin.post(f"{API}/users/{me['id']}/deactivate")
    assert res.status_code == 409 and res.json()["code"] == "CANNOT_CHANGE_SELF"


async def test_last_super_admin_is_protected(admin) -> None:
    me = (await admin.get(f"{API}/me")).json()
    res = await admin.put(f"{API}/users/{me['id']}/roles", json={"role_ids": []})
    assert res.status_code == 409 and res.json()["code"] == "LAST_SUPER_ADMIN"

    super_admin_id = me["roles"][0]["id"]
    second = await _create_user(admin, "second@example.com", [super_admin_id])
    res = await admin.put(f"{API}/users/{me['id']}/roles", json={"role_ids": []})
    assert res.status_code == 200 and res.json()["roles"] == []
    assert second["roles"][0]["name"] == "Super Admin"


async def test_admin_password_reset_forces_change_and_logs_out(admin, db) -> None:
    user = await _create_user(admin, "reset@example.com")
    async with make_client() as c:
        await login(c, "reset@example.com", STAFF_PASSWORD)
        res = await admin.post(
            f"{API}/users/{user['id']}/password/reset", json={"new_password": "TempPass999"}
        )
        assert res.status_code == 204
        assert (await c.get(f"{API}/me")).status_code == 401
        body = await login(c, "reset@example.com", "TempPass999")
        assert body["password_change_required"] is True


# --- own password --------------------------------------------------------------------------------------


async def test_change_password_rules(admin) -> None:
    url = f"{API}/me/security/password/change"
    wrong = await admin.post(url, json={"current_password": "x", "new_password": "NewPass123"})
    assert wrong.json()["code"] == "INVALID_PASSWORD"
    weak = await admin.post(url, json={"current_password": ADMIN_PASSWORD, "new_password": "short"})
    assert weak.status_code == 422 and weak.json()["code"] == "PASSWORD_POLICY"
    reused = await admin.post(url, json={"current_password": ADMIN_PASSWORD, "new_password": ADMIN_PASSWORD})
    assert reused.json()["code"] == "PASSWORD_REUSED"

    async with make_client() as other:
        await login(other, ADMIN_EMAIL, ADMIN_PASSWORD)
        ok = await admin.post(url, json={"current_password": ADMIN_PASSWORD, "new_password": "NewPass123"})
        assert ok.status_code == 204
        assert (await other.get(f"{API}/me")).status_code == 401  # other device logged out
    assert (await admin.get(f"{API}/me")).status_code == 200  # this device stays


async def test_old_password_triggers_change_required(admin, db) -> None:
    auth = (await db.scalars(select(UserAuth))).one()
    auth.last_password_change_at = utcnow() - timedelta(days=91)
    await db.commit()
    async with make_client() as c:
        assert (await login(c, ADMIN_EMAIL, ADMIN_PASSWORD))["password_change_required"] is True


async def test_profile_update(admin) -> None:
    res = await admin.put(f"{API}/me/profile", json={"first_name": "Selam", "language": "am"})
    assert res.status_code == 200
    assert res.json()["first_name"] == "Selam" and res.json()["language"] == "am"


# --- roles ---------------------------------------------------------------------------------------------


async def test_role_lifecycle(admin) -> None:
    role = await _create_role(admin, "Lab Technician", ["arki.identity.user.read"])
    assert (await admin.post(f"{API}/roles", json={"name": "lab technician"})).json()["code"] == "ROLE_EXISTS"

    res = await admin.post(
        f"{API}/roles/{role['id']}/permissions/assign",
        json={"keys": ["arki.identity.role.read", "arki.identity.user.read"]},
    )
    assert res.json()["permission_keys"] == ["arki.identity.role.read", "arki.identity.user.read"]
    res = await admin.post(
        f"{API}/roles/{role['id']}/permissions/remove", json={"keys": ["arki.identity.user.read"]}
    )
    assert res.json()["permission_keys"] == ["arki.identity.role.read"]

    user = await _create_user(admin, "lab@example.com")
    res = await admin.post(f"{API}/roles/{role['id']}/users/assign", json={"user_ids": [user["id"]]})
    assert res.json()["user_count"] == 1
    in_use = await admin.delete(f"{API}/roles/{role['id']}")
    assert in_use.status_code == 409 and in_use.json()["code"] == "ROLE_IN_USE"

    await admin.put(f"{API}/users/{user['id']}/roles", json={"role_ids": []})
    assert (await admin.delete(f"{API}/roles/{role['id']}")).status_code == 204
    assert (await admin.get(f"{API}/roles/{role['id']}")).status_code == 404


async def test_system_role_is_protected(admin) -> None:
    roles = (await admin.get(f"{API}/roles")).json()
    super_admin = next(r for r in roles if r["is_system"])
    assert (await admin.delete(f"{API}/roles/{super_admin['id']}")).json()["code"] == "SYSTEM_ROLE"
    assert (await admin.put(f"{API}/roles/{super_admin['id']}", json={"name": "Boss"})).json()[
        "code"
    ] == "SYSTEM_ROLE"
    res = await admin.post(
        f"{API}/roles/{super_admin['id']}/permissions/remove", json={"keys": ["arki.identity.user.read"]}
    )
    assert res.json()["code"] == "SYSTEM_ROLE"


async def test_permission_catalogue(admin) -> None:
    perms = (await admin.get(f"{API}/permissions")).json()
    keys = {p["key"] for p in perms}
    assert "arki.finance.fiscal-year.close" in keys
    assert {"arki.cms.message.read", "arki.cms.message.update"} <= keys
    assert len(keys) == 49
    assert all(p["key"].startswith(f"arki.{p['module']}.{p['resource']}.") for p in perms)


# --- audit ---------------------------------------------------------------------------------------------


async def test_admin_changes_are_audited(admin, db) -> None:
    user = await _create_user(admin, "audited@example.com")
    await admin.post(f"{API}/users/{user['id']}/deactivate")
    logs = (await admin.get(f"{API}/audit-logs", params={"entity_id": user["id"]})).json()
    assert [entry["action"] for entry in logs["items"]] == ["user.deactivate", "user.create"]
    rows = (await db.scalars(select(AuditLog))).all()
    assert all("password" not in str(r.after or {}).lower() for r in rows)


async def test_audit_log_actor_name_and_filters(admin, db) -> None:
    user = await _create_user(admin, "named@example.com")
    logs = (await admin.get(f"{API}/audit-logs", params={"entity_id": user["id"]})).json()
    assert logs["items"][0]["actor_name"] == "Super Admin"
    db.add_all(
        [
            AuditLog(action="test.system", entity="zz_test", at=datetime(2026, 1, 1, 12, tzinfo=UTC)),
            AuditLog(action="test.system", entity="zz_test", at=datetime(2026, 1, 3, 23, 59, tzinfo=UTC)),
            AuditLog(
                action="test.ghost", entity="zz_test", at=datetime(2026, 1, 5, tzinfo=UTC), actor_id=uuid4()
            ),
        ]
    )
    await db.commit()
    rows = (await admin.get(f"{API}/audit-logs", params={"entity": "zz_test"})).json()["items"]
    assert [r["actor_name"] for r in rows] == [None, None, None]  # unknown actor, no actor

    async def days(**params) -> list[str]:
        res = await admin.get(f"{API}/audit-logs", params={"entity": "zz_test", **params})
        assert res.status_code == 200, res.text
        return [r["at"][:10] for r in res.json()["items"]]

    assert await days(date_from="2026-01-02", date_to="2026-01-03") == ["2026-01-03"]
    assert await days(date_from="2026-01-03") == ["2026-01-05", "2026-01-03"]
    assert await days(date_to="2026-01-01") == ["2026-01-01"]
    assert (await admin.get(f"{API}/audit-logs", params={"date_from": "soon"})).status_code == 422

    filters = (await admin.get(f"{API}/audit-logs/filters")).json()
    assert "zz_test" in filters["entities"] and "user" in filters["entities"]
    assert filters["entities"] == sorted(filters["entities"])
    assert {"test.ghost", "test.system", "user.create"} <= set(filters["actions"])
    assert filters["actions"] == sorted(filters["actions"])
    async with make_client() as anonymous:
        assert (await anonymous.get(f"{API}/audit-logs/filters")).status_code == 401
