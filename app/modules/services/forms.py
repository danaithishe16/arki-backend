"""The booking-form format and the answer checker.

A service's booking form is JSON: {"fields": [FormField, ...]}. The admin builds it, the website renders
it, and the backend checks every submitted answer against it with `validate_answers` (used by service
requests in build step 6). Full format with examples: docs/services.md.
"""

import re
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.core.errors import AppError

FieldType = Literal[
    "text", "textarea", "number", "select", "multiselect", "checkbox", "date", "phone", "email"
]
KEY_PATTERN = r"^[a-z][a-z0-9_]{0,49}$"  # snake_case, used as the JSON key in answers
VALUE_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,49}$"  # option values
PHONE_RE = re.compile(r"^\+?[0-9]{9,15}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TEXT_MAX = {"text": 200, "textarea": 5000}  # default max length when the field sets no `max`


class LocalizedText(BaseModel):
    """Text in English (required) and Amharic (optional). The frontend shows `am` when the visitor chose
    Amharic and it exists, otherwise `en`."""

    en: str = Field(min_length=1, max_length=2000)
    am: str | None = Field(None, max_length=2000)


class FieldOption(BaseModel):
    value: str = Field(pattern=VALUE_PATTERN)
    label: LocalizedText


class FormField(BaseModel):
    key: str = Field(pattern=KEY_PATTERN)
    type: FieldType
    label: LocalizedText
    help: LocalizedText | None = None
    required: bool = False
    # number: smallest/largest value; text/textarea: shortest/longest length; multiselect: fewest/most choices
    min: float | None = None
    max: float | None = None
    options: list[FieldOption] | None = None  # only for select / multiselect

    @model_validator(mode="after")
    def _check(self) -> "FormField":
        needs_options = self.type in ("select", "multiselect")
        if needs_options and not self.options:
            raise ValueError(f"Field '{self.key}': {self.type} needs at least one option")
        if not needs_options and self.options:
            raise ValueError(f"Field '{self.key}': only select/multiselect fields have options")
        if self.options and len({o.value for o in self.options}) != len(self.options):
            raise ValueError(f"Field '{self.key}': option values must be unique")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError(f"Field '{self.key}': min is greater than max")
        return self


class FormSchemaDef(BaseModel):
    fields: list[FormField] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def _unique_keys(self) -> "FormSchemaDef":
        keys = [f.key for f in self.fields]
        duplicates = sorted({k for k in keys if keys.count(k) > 1})
        if duplicates:
            raise ValueError(f"Field keys must be unique: {', '.join(duplicates)}")
        return self


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _check_field(field: FormField, value: Any) -> str | None:
    """Return an error message, or None when the value is acceptable. `value` is never None/empty here."""
    t = field.type
    if t in ("text", "textarea"):
        if not isinstance(value, str):
            return "Must be text"
        low = int(field.min) if field.min is not None else 0
        high = int(field.max) if field.max is not None else TEXT_MAX[t]
        if not low <= len(value.strip()) <= high:
            return f"Must be {low}-{high} characters"
    elif t == "number":
        if not _is_number(value):
            return "Must be a number"
        if field.min is not None and value < field.min:
            return f"Must be at least {field.min:g}"
        if field.max is not None and value > field.max:
            return f"Must be at most {field.max:g}"
    elif t == "select":
        if value not in {o.value for o in field.options or []}:
            return "Choose one of the listed options"
    elif t == "multiselect":
        allowed = {o.value for o in field.options or []}
        if not isinstance(value, list) or not all(isinstance(v, str) and v in allowed for v in value):
            return "Choose from the listed options"
        if len(set(value)) != len(value):
            return "Each option can be chosen once"
        if field.min is not None and len(value) < field.min:
            return f"Choose at least {field.min:g}"
        if field.max is not None and len(value) > field.max:
            return f"Choose at most {field.max:g}"
    elif t == "checkbox":
        if not isinstance(value, bool):
            return "Must be true or false"
        if field.required and value is not True:
            return "Must be ticked"
    elif t == "date":
        if not isinstance(value, str) or not DATE_RE.match(value):
            return "Must be a date like 2026-12-31"
        try:
            date.fromisoformat(value)
        except ValueError:
            return "Must be a real date"
    elif t == "phone":
        if not isinstance(value, str) or not PHONE_RE.match(value):
            return "Must be a phone number like +251911223344"
    elif t == "email":
        if not isinstance(value, str) or not EMAIL_RE.match(value):
            return "Must be an email address"
    return None


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or (isinstance(value, str) and not value.strip())


def validate_answers(form: FormSchemaDef, answers: dict[str, Any]) -> dict[str, Any]:
    """Check customer answers against the form. Returns the cleaned answers (text trimmed, empty optional
    fields dropped). Raises 422 FORM_INVALID with details.errors = [{field, message}] listing every problem,
    so the frontend can show each message under its field."""
    errors: list[dict[str, str]] = []
    known = {f.key for f in form.fields}
    for key in answers:
        if key not in known:
            errors.append({"field": key, "message": "Unknown field"})
    cleaned: dict[str, Any] = {}
    for field in form.fields:
        value = answers.get(field.key)
        if _is_empty(value):
            if field.required:
                errors.append({"field": field.key, "message": "Required"})
            continue
        message = _check_field(field, value)
        if message:
            errors.append({"field": field.key, "message": message})
        else:
            cleaned[field.key] = value.strip() if isinstance(value, str) else value
    if errors:
        raise AppError("FORM_INVALID", "Some answers are not valid", 422, {"errors": errors})
    return cleaned
