"""Standard list response: `{"items": [...], "total": n, "page": p, "page_size": s}`.

Query parameters: `page` (1-based, default 1) and `page_size` (default 20, max 100).
"""

from dataclasses import dataclass
from typing import Generic, TypeVar

from fastapi import Query
from pydantic import BaseModel

T = TypeVar("T")


class Page(BaseModel, Generic[T]):  # noqa: UP046  (pydantic generic model)
    items: list[T]
    total: int
    page: int
    page_size: int


@dataclass
class PageParams:
    page: int
    page_size: int

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


def page_params(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> PageParams:
    return PageParams(page=page, page_size=page_size)
