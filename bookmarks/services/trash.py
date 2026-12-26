"""Recoverable deletion for web actions. Keep rows and assets together until expiry."""

from datetime import timedelta
from hashlib import sha256

from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from huey import crontab
from huey.contrib.djhuey import db_periodic_task

from bookmarks.models import Bookmark

RETENTION = timedelta(hours=24)


def remove(query):
    now = timezone.now()
    return query.update(deleted_at=now, date_modified=now)


def recent(user):
    return Bookmark.all_objects.filter(
        owner=user, deleted_at__gt=timezone.now() - RETENTION
    )


def latest(user):
    return (
        recent(user)
        .values("deleted_at")
        .annotate(count=Count("pk"))
        .order_by("-deleted_at")
        .first()
    )


def undo(user, batch):
    return (
        recent(user)
        .filter(deleted_at=batch)
        .update(deleted_at=None, date_modified=timezone.now())
    )


def archive_version(ids):
    return sha256(",".join(map(str, ids)).encode()).hexdigest()


def archived(user):
    return Bookmark.objects.filter(owner=user, is_archived=True).order_by("pk")


@transaction.atomic
def empty(user, version):
    query = archived(user)
    ids = list(query.select_for_update().values_list("pk", flat=True))
    if not ids or archive_version(ids) != version:
        return False
    # Never remove a newly archived bookmark that was absent from the confirmation.
    now = timezone.now()
    for start in range(0, len(ids), 500):
        query.filter(pk__in=ids[start : start + 500]).update(
            deleted_at=now, date_modified=now
        )
    return True


@db_periodic_task(crontab(minute="17"))
def purge_expired():
    Bookmark.all_objects.filter(deleted_at__lte=timezone.now() - RETENTION).delete()
