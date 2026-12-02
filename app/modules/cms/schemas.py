"""Pydantic request/response schemas for CMS."""

from pydantic import BaseModel, EmailStr, Field


class ContactMessage(BaseModel):
    """Same fields the website form posts: name, email, phone, subject, message."""

    name: str = Field(min_length=1, max_length=200)
    email: EmailStr
    phone: str = ""
    subject: str = ""
    message: str = Field(min_length=1, max_length=5000)
