"""User-requested availability checks, independent of metadata and snapshots."""

import logging
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from bookmarks.models import Bookmark
from bookmarks.services import http_client
from bookmarks.services.tasks import task

logger = logging.getLogger(__name__)

BATCH_SIZE = 50
PENDING_TIMEOUT = timedelta(minutes=15)


def schedule_checks(bookmarks: QuerySet[Bookmark]) -> int:
    """Claim one batch from an owner-scoped queryset, in the supplied order."""
    if settings.LD_DISABLE_BACKGROUND_TASKS:
        return 0

    # A lost task can be resubmitted. The timestamp also identifies this run
    # so an earlier worker cannot replace the result of a newer check.
    started = timezone.now()
    candidates = bookmarks.exclude(
        link_status="pending", link_checked_at__gte=started - PENDING_TIMEOUT
    )
    ids = list(candidates.values_list("pk", flat=True)[:BATCH_SIZE])
    count = (
        candidates.filter(pk__in=ids)
        .order_by()
        .update(link_status="pending", link_checked_at=started, link_http_status=None)
    )
    if count:
        transaction.on_commit(lambda: _enqueue(ids, started))
    return count


@transaction.atomic
def schedule_all(bookmarks: QuerySet[Bookmark], owner_id: int) -> int:
    """Claim a filtered selection and hand the fan-out to the worker."""
    if settings.LD_DISABLE_BACKGROUND_TASKS:
        return 0
    started = timezone.now()
    eligible = bookmarks.filter(owner_id=owner_id).exclude(
        link_status="pending", link_checked_at__gte=started - PENDING_TIMEOUT
    )
    count = eligible.order_by().update(
        link_status="pending", link_checked_at=started, link_http_status=None
    )
    if count:
        transaction.on_commit(lambda: _dispatch_checks(owner_id, started))
    return count


@task(retries=1)
def _dispatch_checks(owner_id, started):
    pending = Bookmark.objects.filter(
        owner_id=owner_id, link_status="pending", link_checked_at=started
    )
    ids = list(pending.order_by("pk").values_list("pk", flat=True))
    for offset in range(0, len(ids), BATCH_SIZE):
        _enqueue(ids[offset : offset + BATCH_SIZE], started)


def _enqueue(ids: list[int], started: datetime):
    for bookmark_id in ids:
        try:
            _check_link_task(bookmark_id, started)
        except Exception:
            logger.exception("Unable to queue link check for bookmark %s", bookmark_id)
            Bookmark.objects.filter(
                pk=bookmark_id, link_status="pending", link_checked_at=started
            ).update(link_status="failed")


@task(retries=1)
def _check_link_task(bookmark_id: int, started: datetime):
    pending = Bookmark.objects.filter(
        pk=bookmark_id, link_status="pending", link_checked_at=started
    )
    if settings.LD_DISABLE_BACKGROUND_TASKS:
        pending.update(link_status="", link_checked_at=None)
        return

    url = pending.values_list("url", flat=True).first()
    if url is None:
        return

    status, code = _check_url(url)
    pending.filter(url=url).update(
        link_status=status, link_http_status=code, link_checked_at=timezone.now()
    )


def _close_redirect(response, **kwargs):
    # Requests normally consumes redirect bodies even with stream=True.
    if response.is_redirect:
        response.close()


def _check_url(url: str) -> tuple[str, int | None]:
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return "failed", None
        if parsed.username is not None:
            return "restricted", None

        # Do not pick up credentials from .netrc or use an environment proxy
        # that would bypass the HTTP client's guarded connection classes.
        options = dict(
            timeout=(4, 6),
            allow_redirects=True,
            max_redirects=5,
            stream=True,
            trust_env=False,
            hooks={"response": _close_redirect},
        )
        with http_client.head(url, **options) as response:
            code = response.status_code
        # Sites sometimes reject HEAD or return a false 404. Confirm with a
        # streamed GET, closing the response without downloading its body.
        if code in (403, 404, 405, 410, 501):
            with http_client.get(url, **options) as response:
                code = response.status_code
    except http_client.BlockedAddressError:
        return "restricted", None
    except (http_client.RequestException, ValueError):
        return "failed", None

    if 200 <= code < 400:
        return "ok", code
    if code in (404, 410):
        return "broken", code
    if code in (401, 403, 407, 429, 451):
        return "restricted", code
    return "failed", code
