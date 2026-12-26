"""Suggest changes without changing Linkding's URL identity or import behavior."""

from urllib.parse import unquote_plus, urlsplit

from django.db.models import Q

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


def duplicate_groups(bookmarks):
    # Only run a library-wide comparison when the owner opens the duplicates tab.
    groups = {}
    for pk, url, normalized in bookmarks.values_list(
        "pk", "url", "url_normalized"
    ).iterator():
        clean = clean_url(url)
        key = normalized if clean == url and normalized else normalize_url(clean)
        groups.setdefault(key, []).append(pk)
    return [ids for ids in groups.values() if len(ids) > 1]


def cleanup_candidates(bookmarks):
    for pk, url in (
        bookmarks.filter(url__contains="?").values_list("pk", "url").iterator()
    ):
        if url != clean_url(url):
            yield pk
