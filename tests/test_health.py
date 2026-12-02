from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health() -> None:
    assert client.get("/health").json() == {"status": "ok"}


def test_contact_form_accepts_website_payload() -> None:
    payload = {
        "name": "Abebe",
        "email": "abebe@example.com",
        "phone": "+251911000000",
        "subject": "Tank cleaning",
        "message": "Please call me.",
    }
    res = client.post("/api/v1/public/contact", json=payload)
    assert res.status_code == 202


def test_me_requires_login() -> None:
    res = client.get("/api/v1/me")
    assert res.status_code == 401
    assert res.json()["code"] == "NOT_AUTHENTICATED"
