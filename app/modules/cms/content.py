"""What each website section may contain. `PUT /cms/sections/{key}` checks the draft against
`SECTION_SCHEMAS[key]` and stores `model_dump(mode="json")`. Rules: docs/cms.md ("Validation").

Every model forbids unknown fields and strips spaces. Titles, headings and names must not be empty;
other text may be empty.
"""

from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
)

IMAGE_PATH_PATTERN = r"^(/[A-Za-z0-9][A-Za-z0-9._/-]*|https://\S+)$"
HTTPS_URL_PATTERN = r"^https://\S+$"


def _no_parent_dirs(value: str) -> str:
    if ".." in value:
        raise ValueError("Path must not contain '..'")
    return value


def _blank_to_none(value: Any) -> Any:
    return None if isinstance(value, str) and not value.strip() else value


# A site path such as /images/hero.webp or /media/ab12.png, or an https:// address.
ImagePath = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=300, pattern=IMAGE_PATH_PATTERN),
    AfterValidator(_no_parent_dirs),
]
# An https:// address without spaces. An empty string counts as "not set" (null).
HttpsUrl = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500, pattern=HTTPS_URL_PATTERN)]
OptionalHttpsUrl = Annotated[HttpsUrl | None, BeforeValidator(_blank_to_none)]

Icon = Literal[
    "check-circle", "star", "shield", "award", "users", "leaf", "droplet", "flask", "building", "wrench",
    "clock", "heart",
]  # fmt: skip


class Content(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SiteContent(Content):
    """Company facts used across the site (header, footer, contact details)."""

    company_name: str = Field(min_length=1, max_length=80)
    tagline: str = Field(max_length=80)
    location: str = Field(max_length=120)
    email: EmailStr
    hours: str = Field(max_length=80)
    phone: str = Field(max_length=30)
    phone_label: str = Field(max_length=60)


class HeroContent(Content):
    badge: str = Field(max_length=120)
    title_before: str = Field(max_length=60)
    title_highlight: str = Field(max_length=60)
    title_after: str = Field(max_length=60)
    description: str = Field(max_length=500)
    primary_cta: str = Field(max_length=40)
    secondary_cta: str = Field(max_length=40)
    image: ImagePath
    stat_value: str = Field(max_length=12)
    stat_label: str = Field(max_length=30)
    chip_title: str = Field(min_length=1, max_length=60)
    chip_text: str = Field(max_length=80)


class ServicesContent(Content):
    """Heading of the services list; the services themselves come from the services catalogue."""

    eyebrow: str = Field(max_length=60)
    title: str = Field(min_length=1, max_length=80)
    lead: str = Field(max_length=300)
    cta_title: str = Field(min_length=1, max_length=80)
    cta_text: str = Field(max_length=300)


class AboutValue(Content):
    name: str = Field(min_length=1, max_length=40)
    text: str = Field(max_length=200)


class AboutContent(Content):
    heading: str = Field(min_length=1, max_length=80)
    mission: str = Field(max_length=600)
    vision: str = Field(max_length=600)
    values: list[AboutValue] = Field(min_length=1, max_length=8)
    eyebrow: str = Field(max_length=60)
    title_before: str = Field(max_length=60)
    title_highlight: str = Field(max_length=60)
    title_after: str = Field(max_length=60)
    paragraphs: list[Annotated[str, Field(max_length=1500)]] = Field(min_length=1, max_length=4)
    checks: list[Annotated[str, Field(max_length=60)]] = Field(max_length=8)
    image: ImagePath


class AdvantageItem(Content):
    icon: Icon
    title: str = Field(min_length=1, max_length=60)
    text: str = Field(max_length=300)


class AdvantagesContent(Content):
    eyebrow: str = Field(max_length=60)
    title: str = Field(min_length=1, max_length=80)
    lead: str = Field(max_length=400)
    items: list[AdvantageItem] = Field(min_length=1, max_length=9)


class ProcessStep(Content):
    title: str = Field(min_length=1, max_length=60)
    text: str = Field(max_length=300)


class ProcessContent(Content):
    eyebrow: str = Field(max_length=60)
    title: str = Field(min_length=1, max_length=80)
    lead: str = Field(max_length=300)
    steps: list[ProcessStep] = Field(min_length=2, max_length=4)


class GalleryImage(Content):
    src: ImagePath
    alt: str = Field(max_length=200)


class GalleryContent(Content):
    eyebrow: str = Field(max_length=60)
    title: str = Field(min_length=1, max_length=80)
    lead: str = Field(max_length=300)
    images: list[GalleryImage] = Field(max_length=12)


class ContactContent(Content):
    eyebrow: str = Field(max_length=60)
    title: str = Field(min_length=1, max_length=80)
    lead: str = Field(max_length=400)
    phone_label: str = Field(max_length=60)
    phone: str = Field(max_length=30)
    emails_label: str = Field(max_length=60)
    emails: list[EmailStr] = Field(min_length=1, max_length=4)
    address_label: str = Field(max_length=60)
    address: str = Field(max_length=200)
    map_url: OptionalHttpsUrl = None
    form_eyebrow: str = Field(max_length=60)
    form_title: str = Field(min_length=1, max_length=80)


class FooterContent(Content):
    description: str = Field(max_length=300)
    facebook_url: OptionalHttpsUrl = None
    linkedin_url: OptionalHttpsUrl = None
    copyright: str = Field(max_length=120)


SECTION_SCHEMAS: dict[str, type[BaseModel]] = {
    "site": SiteContent,
    "hero": HeroContent,
    "services": ServicesContent,
    "about": AboutContent,
    "advantages": AdvantagesContent,
    "process": ProcessContent,
    "gallery": GalleryContent,
    "contact": ContactContent,
    "footer": FooterContent,
}
