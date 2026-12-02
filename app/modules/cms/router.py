"""HTTP routes for CMS and public website content. Contract: docs/api.md section "CMS"."""

from fastapi import APIRouter, status

from app.modules.cms.schemas import ContactMessage

router = APIRouter(tags=["CMS"])


@router.post("/public/contact", status_code=status.HTTP_202_ACCEPTED)
async def submit_contact(body: ContactMessage) -> dict:
    """Receives the website contact form (frontend/components/arki-site.tsx -> formEndpoint).

    TODO(cms): save to cms.form_submissions and raise the `contact.received` notification event.
    """
    return {"status": "received"}
