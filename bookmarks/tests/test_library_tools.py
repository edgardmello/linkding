from django.test import TestCase
from django.urls import reverse

from bookmarks.models import Bookmark
from bookmarks.services.auto_tagging import get_tags
from bookmarks.tests.helpers import BookmarkFactoryMixin


class LibraryToolsTest(TestCase, BookmarkFactoryMixin):
    def setUp(self):
        self.user = self.get_or_create_test_user()
        self.client.force_login(self.user)
        self.index = reverse("linkding:bookmarks.index")
        self.action = reverse("linkding:bookmarks.index.action")
        self.archive = reverse("linkding:bookmarks.archived")
        self.archive_action = reverse("linkding:bookmarks.archived.action")

    def test_pin(self):
        item = self.setup_bookmark(title="A")
        self.setup_bookmark(title="Z")
        other = self.setup_bookmark(user=self.setup_user())
        self.assertEqual(
            self.client.post(self.action, {"pin": other.pk}).status_code, 404
        )
        self.client.post(self.action, {"pin": item.pk})
        for sort in ["added_desc", "title_desc", "title_asc"]:
            response = self.client.get(self.index, {"sort": sort})
            self.assertEqual(response.context["bookmark_list"].items[0].id, item.pk)
        self.client.post(self.action, {"unpin": item.pk})
        self.assertFalse(Bookmark.objects.filter(is_pinned=True).exists())

    def test_site_matches_hosts_only(self):
        site = self.setup_bookmark(url="https://docs.example.org:443/page")
        self.setup_bookmark(url="https://notexample.org/example.org")
        self.setup_bookmark(url="https://example.org.evil.test/", title="example.org")
        for legacy in [True, False]:
            self.user.profile.legacy_search = legacy
            self.user.profile.save()
            response = self.client.get(self.index, {"q": "site:EXAMPLE.org"})
            self.assertEqual(
                [item.id for item in response.context["bookmark_list"].items], [site.pk]
            )

    def test_tag_rules(self):
        self.assertEqual(
            get_tags(
                "example.org web\ntitle:curso study\nurl:/docs/ docs\next:pdf files\next:zip zip",
                "https://example.org/docs/file.PDF?name=a.zip",
                "Curso Python",
            ),
            {"web", "study", "docs", "files"},
        )
