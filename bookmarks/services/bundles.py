from django.db.models import Max

from bookmarks.models import BookmarkBundle, BookmarkSearch, User, UserProfile
from bookmarks.queries import parse_query_string
from bookmarks.services.search_query_parser import (
    AndExpression,
    NotExpression,
    OrExpression,
    SearchQueryParseError,
    SpecialKeywordExpression,
    TagExpression,
    TermExpression,
    parse_search_query,
)


def _flatten(expression, operator):
    if isinstance(expression, operator):
        yield from _flatten(expression.left, operator)
        yield from _flatten(expression.right, operator)
    else:
        yield expression


def fields_from_search(
    search: BookmarkSearch, profile: UserProfile
) -> tuple[dict, bool]:
    """Translate only criteria the bundle editor can represent, flagging omissions."""
    fields = {}
    for field, value in (
        ("filter_unread", search.unread),
        ("filter_shared", search.shared),
    ):
        if value in ("yes", "no"):
            fields[field] = value

    terms, required, excluded = [], [], []
    incomplete = False
    unread = False
    if profile.legacy_search:
        parsed = parse_query_string(search.q)
        terms = parsed["search_terms"]
        required = parsed["tag_names"]
        unread = parsed["unread"]
        incomplete = parsed["untagged"]
    elif search.q:
        try:
            expression = parse_search_query(search.q)
        except SearchQueryParseError:
            return fields, True

        for part in _flatten(expression, AndExpression):
            if isinstance(part, TermExpression) and not part.quoted:
                terms.append(part.term)
            elif isinstance(part, TagExpression):
                required.append(part.tag)
            elif isinstance(part, NotExpression) and isinstance(
                part.operand, TagExpression
            ):
                excluded.append(part.operand.tag)
            elif isinstance(part, OrExpression) and "any_tags" not in fields:
                alternatives = list(_flatten(part, OrExpression))
                if all(isinstance(item, TagExpression) for item in alternatives):
                    fields["any_tags"] = " ".join(item.tag for item in alternatives)
                else:
                    incomplete = True
            elif (
                isinstance(part, SpecialKeywordExpression)
                and part.keyword.lower() == "unread"
            ):
                unread = True
            else:
                incomplete = True

    if unread:
        if search.unread == "no":
            incomplete = True
        else:
            fields["filter_unread"] = "yes"
    if terms and profile.tag_search == UserProfile.TAG_SEARCH_LAX:
        # Bundle text matches never include tags, even in lax search mode.
        incomplete = True
    for field, values in (
        ("search", terms),
        ("all_tags", required),
        ("excluded_tags", excluded),
    ):
        if values:
            fields[field] = " ".join(values)
    return fields, incomplete


def create_bundle(bundle: BookmarkBundle, current_user: User):
    bundle.owner = current_user
    if bundle.order is None:
        max_order_result = BookmarkBundle.objects.filter(owner=current_user).aggregate(
            Max("order", default=-1)
        )
        bundle.order = max_order_result["order__max"] + 1
    bundle.save()
    return bundle


def move_bundle(bundle_to_move: BookmarkBundle, new_order: int):
    user_bundles = list(
        BookmarkBundle.objects.filter(owner=bundle_to_move.owner).order_by("order")
    )

    if new_order != user_bundles.index(bundle_to_move):
        user_bundles.remove(bundle_to_move)
        user_bundles.insert(new_order, bundle_to_move)
        for bundle_index, bundle in enumerate(user_bundles):
            bundle.order = bundle_index

        BookmarkBundle.objects.bulk_update(user_bundles, ["order"])


def delete_bundle(bundle: BookmarkBundle):
    bundle.delete()

    user_bundles = BookmarkBundle.objects.filter(owner=bundle.owner).order_by("order")
    for index, user_bundle in enumerate(user_bundles):
        user_bundle.order = index
    BookmarkBundle.objects.bulk_update(user_bundles, ["order"])
