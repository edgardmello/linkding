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

    def test_empty_archive_requires_current_set_and_undo_preserves_data(self):
        other = self.setup_bookmark(user=self.setup_user(), is_archived=True)
        active = self.setup_bookmark()
        item = self.setup_bookmark(
            is_archived=True, notes="preserve", tags=[self.setup_tag()]
        )
        version = self.client.get(self.archive).context["bookmark_list"].archive_version
        self.assertNotContains(
            self.client.get(self.archive, {"q": "test"}), "Empty archive"
        )
        second = self.setup_bookmark(is_archived=True)
        self.assertEqual(
            self.client.post(
                self.archive_action, {"empty_archive": version}
            ).status_code,
            409,
        )
        version = self.client.get(self.archive).context["bookmark_list"].archive_version
        self.client.post(self.archive_action, {"empty_archive": version})
        self.assertCountEqual(Bookmark.objects.all(), [active, other])
        batch = self.client.get(self.archive).context["bookmark_list"].undo_batch
        self.assertEqual(batch["count"], 2)
        self.client.post(
            self.archive_action, {"undo_remove": batch["deleted_at"].isoformat()}
        )
        self.assertCountEqual(Bookmark.objects.all(), [active, other, item, second])
        item.refresh_from_db()
        self.assertEqual(item.notes, "preserve")
        self.assertEqual(item.tags.count(), 1)
        self.assertTrue(item.is_archived)

    def test_remove_private_undo_and_expiry(self):
        from datetime import timedelta

        from django.utils import timezone

        from bookmarks.services import trash

        item = self.setup_bookmark(shared=True)
        self.client.post(self.action, {"remove": item.pk})
        self.assertFalse(Bookmark.objects.exists())
        batch = trash.latest(self.user)["deleted_at"]
        self.assertEqual(trash.undo(self.setup_user(), batch), 0)
        expired = timezone.now() - timedelta(hours=25)
        Bookmark.all_objects.filter(pk=item.pk).update(deleted_at=expired)
        self.assertEqual(trash.undo(self.user, expired), 0)
        trash.purge_expired.call_local()
        self.assertFalse(Bookmark.all_objects.exists())
