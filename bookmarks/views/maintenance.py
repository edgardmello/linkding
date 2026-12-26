from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from bookmarks.models import Bookmark
from bookmarks.services import link_check, url_cleanup
from bookmarks.utils import normalize_url

TABS = {"duplicates": "Duplicates", "tracking": "URL cleanup", "checks": "Link checks"}
LINK_STATES = {
    "": "Unchecked",
    "pending": "Pending",
    "broken": "Broken",
    "restricted": "Restricted",
    "failed": "Inconclusive",
    "ok": "Working",
}


@login_required
@require_http_methods(["GET", "POST"])
def maintenance(request):
    bookmarks = Bookmark.objects.filter(owner=request.user).order_by("-id")
    tab = request.GET.get("tab", "duplicates")
    if tab not in TABS:
        return HttpResponseBadRequest()
    if request.method == "POST":
        if tab == "tracking" and "clean" in request.POST:
            _clean_bookmark(request, bookmarks)
        elif tab == "checks" and "check" in request.POST:
            ids = request.POST.getlist("bookmark_id")
            if request.POST["check"] != "page":
                ids = [request.POST["check"]]
            if (
                not ids
                or len(ids) > link_check.BATCH_SIZE
                or not all(map(_valid_id, ids))
            ):
                return HttpResponseBadRequest()
            count = link_check.schedule_checks(bookmarks.filter(pk__in=ids))
            if count:
                messages.success(
                    request,
                    f"Queued {count} link check{'s' if count != 1 else ''}. Refresh to see results.",
                )
            else:
                messages.info(request, "No new checks were queued.")
        else:
            return HttpResponseBadRequest()
        return redirect(request.get_full_path())

    context = {"tab": tab, "tabs": TABS}
    number = request.GET.get("page")
    if tab == "checks":
        context.update(_link_checks(bookmarks, number, request.GET.get("state")))
    else:
        # Paginate whole duplicate groups. Only load titles for the current page.
        if tab == "duplicates":
            groups = url_cleanup.duplicate_groups(bookmarks)
        else:
            groups = [[pk] for pk in url_cleanup.cleanup_candidates(bookmarks)]
        page = Paginator(groups, 25).get_page(number)
        records = bookmarks.only("url", "title", "is_archived").in_bulk(
            [pk for group in page for pk in group]
        )
        context["page"] = page
        context["groups"] = [
            [records[pk] for pk in group if pk in records] for group in page
        ]
        if tab == "tracking":
            keys = {}
            for bookmark in records.values():
                bookmark.clean_url = url_cleanup.clean_url(bookmark.url)
                keys[bookmark.pk] = normalize_url(bookmark.clean_url)
            existing = set(
                bookmarks.filter(url_normalized__in=keys.values()).values_list(
                    "url_normalized", flat=True
                )
            )
            for bookmark in records.values():
                bookmark.has_clean_copy = keys[bookmark.pk] in existing
    return render(request, "settings/maintenance.html", context)


def _valid_id(value):
    return len(value) <= 18 and value.isascii() and value.isdecimal()


@transaction.atomic
def _clean_bookmark(request, bookmarks):
    pk = request.POST["clean"]
    if not _valid_id(pk):
        messages.error(request, "Invalid bookmark.")
        return
    bookmark = get_object_or_404(bookmarks.select_for_update(), pk=pk)
    clean = url_cleanup.clean_url(bookmark.url)
    if bookmark.url != request.POST.get("original_url") or clean == bookmark.url:
        messages.error(request, "This URL changed. Review it again before cleaning.")
        return
    if Bookmark.query_existing(request.user, clean).exclude(pk=pk).exists():
        messages.error(
            request, "The clean URL already exists. Review it under Duplicates."
        )
        return
    # Change only the URL and its derived state. Do not re-tag or refetch the page.
    bookmark.url = clean
    bookmark.date_modified = timezone.now()
    bookmark.clear_link_check()
    bookmark.save(
        update_fields=[
            "url",
            "url_normalized",
            "date_modified",
            "link_status",
            "link_http_status",
            "link_checked_at",
        ]
    )
    messages.success(request, "Tracking parameters removed.")


def _link_checks(bookmarks, number, state):
    counts = dict(bookmarks.order_by().values_list("link_status").annotate(Count("pk")))
    if state in LINK_STATES:
        bookmarks = bookmarks.filter(link_status=state)
    else:
        state = "all"
    page = Paginator(bookmarks, link_check.BATCH_SIZE).get_page(number)
    for bookmark in page:
        bookmark.status_label = LINK_STATES[bookmark.link_status]
    return {
        "state": state,
        "page": page,
        "states": [("all", "All", sum(counts.values()))]
        + [(key, label, counts.get(key, 0)) for key, label in LINK_STATES.items()],
        "checks_disabled": settings.LD_DISABLE_BACKGROUND_TASKS,
    }
