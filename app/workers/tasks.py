"""Background tasks. Each task must be idempotent (safe to retry)."""

from app.workers.celery_app import celery_app


@celery_app.task(bind=True, max_retries=3)
def send_notification(self, notification_id: str) -> None:
    """Render + send one queued notification; retry 1, 5, 30 minutes, then fallback provider.

    TODO(notifications): implement.
    """
