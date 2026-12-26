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
        if "bulk" in request.POST:
            return _bulk_action(request, bookmarks, tab)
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
        include_resolved = request.GET.get("resolved") == "yes"
        groups = url_cleanup.review_groups(bookmarks, tab, include_resolved)
        context.update(
            page=Paginator(groups, 25).get_page(number),
            total=sum(g["eligible"] for g in groups),
            include_resolved=include_resolved,
        )
    return render(request, "settings/maintenance.html", context)


@transaction.atomic
def _bulk_action(request, bookmarks, tab):
    action = request.POST["bulk"]
    across = request.POST.get("scope") == "all"
    values = request.POST.getlist("selected")
    if not (across or values) or len(values) > 50 or not all(map(_valid_id, values)):
        return HttpResponseBadRequest()
    ids = {int(value) for value in values}
    if tab == "checks":
        state = request.GET.get("state", "all")
        if state in LINK_STATES:
            bookmarks = bookmarks.filter(link_status=state)
        elif state != "all":
            return HttpResponseBadRequest()
        if not across:
            bookmarks = bookmarks.filter(pk__in=ids)
        if action == "check":
            count = link_check.schedule_all(bookmarks, request.user.pk)
            message = f"Queued {count} link check{'s' if count != 1 else ''}. Refresh to see results."
        elif action == "archive":
            count = bookmarks.filter(
                is_archived=False, link_status="broken", link_http_status__in=[404, 410]
            ).update(is_archived=True, date_modified=timezone.now())
            message = f"Archived {count} broken link{'s' if count != 1 else ''}."
        else:
            return HttpResponseBadRequest()
    else:
        groups = [
            group
            for group in url_cleanup.review_groups(bookmarks.select_for_update(), tab)
            if group["eligible"] and (across or group["id"] in ids)
        ]
        if tab == "tracking" and action == "clean":
            count = url_cleanup.apply_cleanup(bookmarks, groups)
            message = f"Cleaned {count} URL{'s' if count != 1 else ''}."
            skipped = len(groups) - count
            if skipped:
                message += f" Skipped {skipped} conflicting URLs."
        elif tab == "duplicates" and action == "archive":
            copies = []
            for group in groups:
                keep = request.POST.get(f"keep_{group['id']}", str(group["id"]))
                active = [b.pk for b in group["items"] if not b.is_archived]
                if not _valid_id(keep) or int(keep) not in active:
                    return HttpResponseBadRequest()
                copies.extend(pk for pk in active if pk != int(keep))
            count = 0
            for start in range(0, len(copies), 500):
                count += bookmarks.filter(
                    pk__in=copies[start : start + 500], is_archived=False
                ).update(is_archived=True, date_modified=timezone.now())
            message = f"Archived {count} duplicate{'s' if count != 1 else ''}. No bookmarks were deleted."
        else:
            return HttpResponseBadRequest()
    messages.success(request, message)
    return redirect(request.get_full_path())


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
        "total": page.paginator.count,
        "broken": bookmarks.filter(link_status="broken", is_archived=False).count(),
        "pending": counts.get("pending", 0),
        "page": page,
        "states": [("all", "All", sum(counts.values()))]
        + [(key, label, counts.get(key, 0)) for key, label in LINK_STATES.items()],
        "checks_disabled": settings.LD_DISABLE_BACKGROUND_TASKS,
    }
