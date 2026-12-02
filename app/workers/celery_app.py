"""Celery app for slow work: email/SMS dispatch, reminders, PDFs, AI indexing, fiscal-year close."""

from celery import Celery

from app.core.config import settings

celery_app = Celery(
    "arki",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.workers.tasks"],
)
celery_app.conf.update(task_acks_late=True, timezone="Africa/Addis_Ababa")
