from unittest.mock import patch

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from huey.contrib.djhuey import HUEY as huey

from bookmarks.models import Bookmark
from bookmarks.services import (
    assets,
    bookmarks,
    link_check,
    url_cleanup,
    website_loader,
)
from bookmarks.tests.helpers import BookmarkFactoryMixin
from bookmarks.utils import normalize_url


class CleanUrlTest(SimpleTestCase):
    def test_preserve_non_tracking_parts_verbatim(self):
        address = "https://EXAMPLE.org/a%20b/;x"
        url = address + "?a=a+b&FbClid=123&a=%20&%75tm_source=x&blank=&flag#utm_ref=x"
        self.assertEqual(
            url_cleanup.clean_url(url), address + "?a=a+b&a=%20&blank=&flag#utm_ref=x"
        )
        self.assertEqual(
            url_cleanup.clean_url(address + "?utm_medium=x&gclid=abc#fragment"),
            address + "#fragment",
        )

    def test_skip_sensitive_and_unrelated_urls(self):
        for url in (
            "https://example.com/?utm_campaign=a&X-Amz-Signature=123",
            "https://example.com/?sig=abc&fbclid=x",
            "https://example.com/?ref=x&v=abc&not_utm_source=a",
            "https://example.com/#/?utm_source=a",
            "https://user:pw@example.com/?utm_campaign=a",
            "https://[bad?fbclid=x",
            "ftp://example.com/?utm_source=x",
        ):
            with self.subTest(url=url):
                self.assertEqual(url_cleanup.clean_url(url), url)


class MaintenanceTests(TestCase, BookmarkFactoryMixin):
    def setUp(self):
        self.user = self.get_or_create_test_user()
        self.client.force_login(self.user)
        self.url = reverse("linkding:settings.maintenance")
        self.cleanup = self.url + "?tab=tracking"
        self.checks = self.url + "?tab=checks"
        self.original = "https://example.org/a?utm_source=one&id=2#p"
        self.cleaned = "https://example.org/a?id=2#p"

    def test_private_and_read_only_by_default(self):
        other = self.setup_bookmark(
            user=self.setup_user(), url=self.original, shared=True
        )
        own = self.setup_bookmark(url=self.cleaned)
        self.assertNotContains(self.client.get(self.url), own.title)
        self.assertNotContains(self.client.get(self.cleanup), other.title)
        self.assertNotContains(self.client.get(self.checks), other.title)
        self.assertEqual(
            self.client.post(
                self.cleanup, {"clean": other.pk, "original_url": other.url}
            ).status_code,
            404,
        )
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
        other.refresh_from_db()
        self.assertEqual(other.url, self.original)

    def test_duplicates_include_archive_but_respect_query_and_fragment(self):
        first = self.setup_bookmark(url=self.original)
        second = self.setup_bookmark(
            url="https://EXAMPLE.org/a/?id=2&fbclid=other#p", is_archived=True
        )
        third = self.setup_bookmark(url=self.cleaned)
        fourth = self.setup_bookmark(url=self.cleaned.replace("id=2", "id=3"))
        fifth = self.setup_bookmark(url=self.cleaned + "1")
        response = self.client.get(self.url)
        self.assertContains(response, "1 possible duplicate group")
        for item in [first, second, third]:
            self.assertContains(response, item.title)
        for item in [fourth, fifth]:
            self.assertNotContains(response, item.title)
        self.assertEqual(Bookmark.objects.count(), 5)

    def test_cleanup_only_changes_reviewed_url_and_invalidates_check(self):
        tag = self.setup_tag()
        item = self.setup_bookmark(
            url=self.original, notes="keep", tags=[tag], is_archived=True
        )
        Bookmark.objects.filter(pk=item.pk).update(
            link_status="broken",
            link_http_status=410,
            link_checked_at=timezone.now(),
            access_count=12,
        )
        response = self.client.get(self.cleanup)
        self.assertContains(response, self.cleaned)
        self.client.post(self.cleanup, {"clean": item.pk, "original_url": "old"})
        item.refresh_from_db()
        self.assertEqual(item.url, self.original)
        response = self.client.post(
            self.cleanup, {"clean": item.pk, "original_url": self.original}
        )
        self.assertRedirects(response, self.cleanup)
        item.refresh_from_db()
        self.assertEqual(item.url, self.cleaned)
        self.assertEqual(item.url_normalized, normalize_url(self.cleaned))
        self.assertEqual(item.link_status, "")
        self.assertIsNone(item.link_http_status)
        self.assertIsNone(item.link_checked_at)
        self.assertTrue(item.is_archived)
        self.assertEqual(item.access_count, 12)
        self.assertEqual(item.notes, "keep")
        self.assertEqual(list(item.tags.all()), [tag])
        self.assertNotContains(self.client.get(self.cleanup), item.title)

    def test_cleanup_refuses_collision(self):
        item = self.setup_bookmark(url=self.original)
        self.setup_bookmark(url=self.cleaned, is_archived=True)
        self.assertContains(self.client.get(self.cleanup), "Already saved")
        response = self.client.post(
            self.cleanup, {"clean": item.pk, "original_url": item.url}, follow=True
        )
        self.assertContains(response, "The clean URL already exists")
        item.refresh_from_db()
        self.assertEqual(item.url, self.original)
        self.assertEqual(Bookmark.objects.count(), 2)

    @override_settings(LD_DISABLE_BACKGROUND_TASKS=True)
    def test_stale_edit_and_snapshot_do_not_undo_activity_or_checks(self):
        self.setup_temp_assets_dir()
        stale = self.setup_bookmark()
        now = timezone.now()
        Bookmark.objects.filter(pk=stale.pk).update(
            access_count=3, date_accessed=now, link_status="ok", link_checked_at=now
        )
        stale.title = "New title"
        bookmarks.update_bookmark(stale, "", self.user)
        assets.upload_snapshot(stale, b"<html>Saved</html>")
        stale.refresh_from_db()
        self.assertEqual(stale.title, "New title")
        self.assertEqual(stale.access_count, 3)
        self.assertEqual(stale.date_accessed, now)
        self.assertEqual(stale.link_status, "ok")
        self.assertEqual(stale.link_checked_at, now)

    @patch.object(website_loader, "load_website_metadata")
    def test_new_bookmark_advice_does_not_change_exact_match_api(self, metadata):
        metadata.return_value.to_dict.return_value = {}
        url = reverse("linkding:bookmark-check")
        self.setup_bookmark(user=self.setup_user(), url=self.cleaned)
        params = {"url": self.original, "review_url": "true"}
        self.assertEqual(self.client.get(url, params).json()["clean_url"], self.cleaned)
        saved = self.setup_bookmark(url=self.original)
        for candidate in (self.cleaned, self.cleaned.replace("id=2", "id=2&fbclid=x")):
            params["url"] = candidate
            result = self.client.get(url, params).json()
            self.assertEqual(result["similar_bookmark_id"], saved.pk)
            self.assertIsNone(result["bookmark"])
            self.assertNotIn("clean_url", result)
        exact = self.client.get(url, {"url": saved.url, "review_url": "true"}).json()
        self.assertEqual(exact["bookmark"]["id"], saved.pk)
        self.assertNotIn("similar_bookmark_id", exact)
        legacy = self.client.get(url, {"url": self.cleaned}).json()
        self.assertEqual(set(legacy), {"bookmark", "auto_tags", "metadata"})

    @override_settings(LD_DISABLE_BACKGROUND_TASKS=False)
    def test_check_only_requested_owned_bookmarks(self):
        own = self.setup_bookmark()
        other = self.setup_bookmark(user=self.setup_user())
        untouched = self.setup_bookmark()
        with (
            patch.object(link_check, "_enqueue") as enqueue,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.client.get(self.checks)
            self.assertFalse(Bookmark.objects.filter(link_status="pending").exists())
            response = self.client.post(
                self.checks, {"check": "page", "bookmark_id": [own.pk, other.pk]}
            )
            self.assertRedirects(response, self.checks)
        self.assertEqual(enqueue.call_args.args[0], [own.pk])
        self.assertEqual(list(Bookmark.objects.filter(link_status="pending")), [own])
        self.assertContains(self.client.get(self.checks), "Pending (1)")
        filtered = self.client.get(self.checks + "&state=pending")
        self.assertContains(filtered, own.title)
        self.assertNotContains(filtered, untouched.title)
        with self.captureOnCommitCallbacks(execute=False):
            self.client.post(self.checks, {"check": untouched.pk})
        untouched.refresh_from_db()
        self.assertEqual(untouched.link_status, "pending")

    @override_settings(LD_DISABLE_BACKGROUND_TASKS=True)
    def test_disabled_and_invalid_batches(self):
        item = self.setup_bookmark()
        self.assertNotContains(self.client.get(self.checks), "Check this page")
        self.client.post(self.checks, {"check": item.pk})
        for ids in ([], ["invalid"], [item.pk] * (link_check.BATCH_SIZE + 1)):
            response = self.client.post(
                self.checks, {"check": "page", "bookmark_id": ids}
            )
            self.assertEqual(response.status_code, 400)
        item.refresh_from_db()
        self.assertEqual(item.link_status, "")

    def test_bulk_clean_skips_conflicts_and_other_owners(self):
        other = self.setup_bookmark(user=self.setup_user(), url=self.original)
        first = self.setup_bookmark(url=self.original, notes="keep")
        second = self.setup_bookmark(url=self.original.replace("one", "two"))
        self.setup_bookmark(url="https://example.org/b")
        blocked = self.setup_bookmark(url="https://example.org/b?fbclid=x")
        self.assertRedirects(
            self.client.post(self.cleanup, {"bulk": "clean", "scope": "all"}),
            self.cleanup,
        )
        first.refresh_from_db()
        self.assertEqual(first.url, self.cleaned)
        self.assertEqual(first.notes, "keep")
        for item in (other, second, blocked):
            original = item.url
            item.refresh_from_db()
            self.assertEqual(item.url, original)

    def test_archive_selected_duplicates_only(self):
        copy = self.setup_bookmark(url=self.original, notes="keep")
        clean = self.setup_bookmark(url=self.cleaned)
        self.setup_bookmark(url="https://example.org/b")
        self.setup_bookmark(url="https://example.org/b?fbclid=x")
        self.client.post(self.url, {"bulk": "archive", "selected": [clean.pk]})
        self.assertEqual(list(Bookmark.objects.filter(is_archived=True)), [copy])
        self.assertContains(self.client.get(self.url), "1 possible duplicate group")
        self.assertContains(
            self.client.get(self.url + "?resolved=yes"), "2 possible duplicate groups"
        )

    @override_settings(LD_DISABLE_BACKGROUND_TASKS=False)
    @patch.object(link_check, "_enqueue")
    def test_check_filtered_results_across_pages(self, enqueue):
        self.addCleanup(setattr, huey, "immediate", huey.immediate)
        huey.immediate = True
        other = self.setup_bookmark(user=self.setup_user())
        good = self.setup_bookmark()
        Bookmark.objects.filter(pk=good.pk).update(link_status="ok")
        ids = [self.setup_bookmark().pk for _ in range(51)]
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(self.checks + "&state=", {"bulk": "check", "scope": "all"})
        self.assertEqual(
            [c.args[0] for c in enqueue.call_args_list], [ids[:50], ids[50:]]
        )
        self.assertFalse(
            Bookmark.objects.filter(
                pk__in=[good.pk, other.pk], link_status="pending"
            ).exists()
        )

    def test_only_archive_confirmed_broken_links(self):
        broken = self.setup_bookmark()
        failed = self.setup_bookmark()
        Bookmark.objects.filter(pk=broken.pk).update(
            link_status="broken", link_http_status=410
        )
        Bookmark.objects.filter(pk=failed.pk).update(
            link_status="failed", link_http_status=503
        )
        self.assertEqual(
            self.client.post(self.checks, {"bulk": "archive"}).status_code, 400
        )
        self.client.post(self.checks, {"bulk": "archive", "scope": "all"})
        self.assertEqual(list(Bookmark.objects.filter(is_archived=True)), [broken])
