"""Suggest changes without changing Linkding's URL identity or import behavior."""

from urllib.parse import unquote_plus, urlsplit

from django.db.models import Q
from django.utils import timezone

from bookmarks.models import Bookmark
from bookmarks.utils import normalize_url

TRACKING_KEYS = {"fbclid", "gclid", "dclid", "msclkid", "ttclid", "mc_cid", "mc_eid"}
SIGNATURE_KEYS = {"signature", "sig", "x-amz-signature", "x-goog-signature"}


def clean_url(url: str) -> str:
    # Never re-encode unrelated parameters, paths or fragments. In particular,
    # repeated keys, ordering, empty values and encoded delimiters can matter.
    address, hash_mark, fragment = url.partition("#")
    base, _, query = address.partition("?")
    if not query:
        return url
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username is not None
        ):
            return url
    except ValueError:
        return url

    parts = query.split("&")
    kept = []
    for part in parts:
        key = unquote_plus(part.partition("=")[0]).lower()
        if key in SIGNATURE_KEYS:
            return url
        if not key.startswith("utm_") and key not in TRACKING_KEYS:
            kept.append(part)
    if len(parts) == len(kept):
        return url
    return base + ("?" + "&".join(kept) if kept else "") + hash_mark + fragment


def find_similar(user, url: str) -> Bookmark | None:
    """Only compare variants of this path, including previously saved trackers."""
    clean = clean_url(url)
    key = normalize_url(clean)
    base = key.partition("#")[0].partition("?")[0]
    if not base:
        return None
    candidates = (
        Bookmark.objects.filter(owner=user)
        .filter(
            Q(url_normalized=key)
            | Q(url_normalized="", url=clean)
            | Q(url_normalized__startswith=base + "?")
        )
        .only("id", "url")
    )
    for bookmark in candidates.iterator():
        if normalize_url(clean_url(bookmark.url)) == key:
            return bookmark
    return None


def review_groups(bookmarks, tab, include_resolved=False):
    """Build the same actionable groups for display and execution."""
    records = bookmarks.only(
        "id", "url", "url_normalized", "is_archived", "title"
    ).order_by("date_added", "pk")
    groups = {}
    existing = set()
    for bookmark in records.iterator():
        normalized = bookmark.url_normalized or normalize_url(bookmark.url)
        existing.add(normalized)
        clean = clean_url(bookmark.url)
        if tab == "tracking":
            if clean != bookmark.url:
                bookmark.clean_url = clean
                groups[bookmark.pk] = [bookmark]
        else:
            key = normalized if clean == bookmark.url else normalize_url(clean)
            bookmark.has_tracking = clean != bookmark.url
            groups.setdefault(key, []).append(bookmark)

    results = []
    for items in groups.values():
        if tab == "tracking":
            item = items[0]
            item.has_clean_copy = normalize_url(item.clean_url) in existing
            eligible = not item.has_clean_copy
        else:
            if len(items) < 2:
                continue
            # Stable sort retains the oldest bookmark among equivalent choices.
            items.sort(key=lambda item: (item.is_archived, item.has_tracking))
            eligible = not items[1].is_archived
            if not eligible and not include_resolved:
                continue
        results.append({"id": items[0].pk, "items": items, "eligible": eligible})
    return results


def apply_cleanup(bookmarks, groups):
    """Reserve each target once, including collisions within the same batch."""
    updates = []
    reserved = set()
    for group in groups:
        item = group["items"][0]
        key = normalize_url(item.clean_url)
        if item.has_clean_copy or key in reserved:
            continue
        reserved.add(key)
        item.url = item.clean_url
        item.url_normalized = key
        item.date_modified = timezone.now()
        item.clear_link_check()
        updates.append(item)
    return bookmarks.bulk_update(
        updates,
        [
            "url",
            "url_normalized",
            "date_modified",
            "link_status",
            "link_http_status",
            "link_checked_at",
        ],
        batch_size=100,
    )
