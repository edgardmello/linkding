from datetime import timedelta

from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from bookmarks import queries
from bookmarks.models import Bookmark, BookmarkSearch
from bookmarks.tests.helpers import BookmarkFactoryMixin


class BookmarkAccessTestCase(TestCase, BookmarkFactoryMixin):
    def setUp(self):
        self.user = self.get_or_create_test_user()
        self.client.force_login(self.user)
        self.bookmark = self.setup_bookmark(unread=True)
        self.url = reverse("linkding:bookmarks.access")
        self.index = reverse("linkding:bookmarks.index")

    def enable_tracking(self):
        self.user.profile.enable_access_tracking = True
        self.user.profile.save()

    def test_disabled_by_default(self):
        response = self.client.get(self.index)
        self.assertNotContains(response, "data-access-url")
        self.assertNotContains(response, "data-access-id")
        self.assertNotContains(response, "Recently opened")
        self.assertNotContains(response, "Never opened")
        response = self.client.post(self.url, {"bookmark_id": self.bookmark.pk})
        self.assertEqual(response.status_code, 403)
        self.bookmark.refresh_from_db()
        self.assertEqual(self.bookmark.access_count, 0)
        self.assertIsNone(self.bookmark.date_accessed)

    def test_record_access_preserves_link_and_bookmark_state(self):
        self.enable_tracking()
        original_modified = self.bookmark.date_modified
        response = self.client.get(self.index)
        self.assertContains(response, f'href="{self.bookmark.url}"')
        self.assertContains(response, f'data-access-id="{self.bookmark.id}"')
        self.assertContains(response, "Recently opened")
        self.assertContains(response, "Most opened")
        self.assertContains(response, "Never opened")
        for _ in range(2):
            response = self.client.post(self.url, {"bookmark_id": self.bookmark.pk})
            self.assertEqual(response.status_code, 204)
        self.bookmark.refresh_from_db()
        self.assertEqual(self.bookmark.access_count, 2)
        self.assertIsNotNone(self.bookmark.date_accessed)
        self.assertEqual(self.bookmark.date_modified, original_modified)
        self.assertTrue(self.bookmark.unread)
        response = self.client.get(self.index, {"details": self.bookmark.pk})
        self.assertContains(response, "Last opened")
        self.assertContains(response, "(2 total)")

    def test_only_owner_can_post_with_csrf(self):
        self.enable_tracking()
        other = self.setup_bookmark(user=self.setup_user(), shared=True)
        data = {"bookmark_id": other.pk}
        self.assertEqual(self.client.get(self.url, data).status_code, 405)
        self.assertEqual(self.client.post(self.url, data).status_code, 404)
        self.assertEqual(self.client.post(self.url, {}).status_code, 400)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        data = {"bookmark_id": self.bookmark.pk}
        self.assertEqual(client.post(self.url, data).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.post(self.url, data).status_code, 302)
        self.assertFalse(Bookmark.objects.filter(access_count__gt=0).exists())

    def test_private_filters_and_order(self):
        self.enable_tracking()
        recent = self.setup_bookmark()
        frequent = self.setup_bookmark()
        now = timezone.now()
        Bookmark.objects.filter(pk=recent.pk).update(date_accessed=now, access_count=1)
        Bookmark.objects.filter(pk=frequent.pk).update(
            date_accessed=now - timedelta(days=1), access_count=3
        )

        def results(**options):
            return list(
                queries.query_bookmarks(
                    self.user, self.user.profile, BookmarkSearch(**options)
                )
            )

        self.assertEqual(
            results(sort="accessed_desc"), [recent, frequent, self.bookmark]
        )
        self.assertEqual(
            results(sort="access_count_desc"), [frequent, recent, self.bookmark]
        )
        self.assertEqual(results(accessed="no"), [self.bookmark])
        self.assertEqual(
            results(accessed="yes", sort="accessed_desc"), [recent, frequent]
        )

        self.user.profile.enable_access_tracking = False
        self.assertEqual(results(accessed="no", sort="accessed_desc"), results())

    def test_shared_lists_do_not_reveal_activity(self):
        self.enable_tracking()
        other = self.setup_user()
        other.profile.enable_sharing = True
        other.profile.enable_access_tracking = True
        other.profile.save()
        older, newer = self.setup_numbered_bookmarks(2, user=other, shared=True)
        Bookmark.objects.filter(pk=older.pk).update(
            date_accessed=timezone.now(), access_count=5
        )
        response = self.client.get(
            reverse("linkding:bookmarks.shared"),
            {
                "user": other.username,
                "sort": "access_count_desc",
                "accessed": "yes",
                "details": older.pk,
            },
        )
        self.assertEqual(
            [item.id for item in response.context["bookmark_list"].items],
            [newer.id, older.id],
        )
        self.assertNotContains(response, "Last opened")
        self.assertNotContains(response, "data-access-id")
        self.assertNotContains(response, "Never opened")

    def test_save_and_override_open_history_preferences(self):
        self.enable_tracking()
        self.client.post(self.url, {"bookmark_id": self.bookmark.pk})
        response = self.client.post(
            self.index,
            {"save": "", "accessed": "no", "sort": "access_count_desc"},
            follow=True,
        )
        self.assertEqual(response.context["bookmark_list"].bookmarks_total, 0)
        self.assertContains(response, 'value="access_count_desc" selected')
        self.assertContains(response, "accessed=off")
        response = self.client.get(self.index, {"accessed": "off"})
        self.assertEqual(response.context["bookmark_list"].bookmarks_total, 1)

        self.user.profile.refresh_from_db()
        self.user.profile.enable_access_tracking = False
        self.user.profile.save()
        response = self.client.get(self.index)
        self.assertEqual(response.context["bookmark_list"].bookmarks_total, 1)
        self.assertContains(response, 'value="added_desc" selected')
        self.assertNotContains(response, "Never opened")
