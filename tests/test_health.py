from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import API

client = TestClient(app)


def test_health() -> None:
    assert client.get("/health").json() == {"status": "ok"}


async def test_contact_form_accepts_website_payload(client) -> None:
    """Uses the SQLite test database (the message is stored); see test_cms.py for the inbox."""
    payload = {
        "name": "Abebe",
        "email": "abebe@example.com",
        "phone": "+251911000000",
        "subject": "Tank cleaning",
        "message": "Please call me.",
    }
    res = await client.post(f"{API}/public/contact", json=payload)
    assert res.status_code == 202


def test_me_requires_login() -> None:
    res = client.get("/api/v1/me")
    assert res.status_code == 401
    assert res.json()["code"] == "NOT_AUTHENTICATED"
