from django import template

from bookmarks.forms import BookmarkSearchForm
from bookmarks.models import BookmarkSearch

register = template.Library()


@register.inclusion_tag(
    "bookmarks/search.html", name="bookmark_search", takes_context=True
)
def bookmark_search(context, search: BookmarkSearch, mode: str = ""):
    search_form = BookmarkSearchForm(search, editable_fields=["q"])

    fields = ["sort"]
    if mode != "shared":
        fields.extend(["shared", "unread"])
        if context["request"].user_profile.enable_access_tracking:
            fields.append("accessed")
    preferences_form = BookmarkSearchForm(search, editable_fields=fields)
    return {
        "request": context["request"],
        "app_version": context["app_version"],
        "search": search,
        "search_form": search_form,
        "preferences_form": preferences_form,
        "mode": mode,
    }
