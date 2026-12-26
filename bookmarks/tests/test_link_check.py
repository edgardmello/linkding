import io
import ipaddress
from datetime import timedelta
from unittest.mock import patch

import requests
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from huey.contrib.djhuey import HUEY as huey
from urllib3.response import HTTPResponse

from bookmarks.models import Bookmark
from bookmarks.services import bookmarks, http_client, importer, link_check
from bookmarks.tests.helpers import (
    BookmarkFactoryMixin,
    BookmarkHtmlTag,
    ImportTestMixin,
)


def response(status, location=None):
    result = requests.Response()
    result.status_code = status
    result.url = "https://example.com/"
    result.raw = HTTPResponse(body=io.BytesIO(b"unused"), preload_content=False)
    if location:
        result.headers["Location"] = location
    return result


@patch.object(http_client.GuardedHTTPAdapter, "send")
class LinkCheckTests(SimpleTestCase):
    def test_check_follows_redirects_without_reading_bodies(self, send):
        redirect = response(302, "/target")
        target = response(200)
        send.side_effect = [redirect, target]
        with (
            patch("requests.sessions.get_netrc_auth") as netrc,
            patch("requests.sessions.get_environ_proxies") as proxies,
        ):
            self.assertEqual(link_check._check_url(redirect.url), ("ok", 200))
        netrc.assert_not_called()
        proxies.assert_not_called()
        self.assertEqual(send.call_args.args[0].url, "https://example.com/target")
        self.assertEqual(send.call_args.args[0].method, "HEAD")
        self.assertTrue(send.call_args.kwargs["stream"])
        self.assertTrue(send.call_args.kwargs["timeout"])
        for result in (redirect, target):
            self.assertTrue(result.raw.closed)
            self.assertEqual(result.raw.tell(), 0)

    def test_confirm_against_get_before_marking_broken(self, send):
        for initial, final, expected in [
            (405, 200, "ok"),
            (404, 200, "ok"),
            (404, 404, "broken"),
            (410, 410, "broken"),
            (403, 403, "restricted"),
        ]:
            with self.subTest(initial=initial, final=final):
                result = response(final)
                send.side_effect = [response(initial), result]
                self.assertEqual(link_check._check_url(result.url), (expected, final))
                self.assertEqual(send.call_args.args[0].method, "GET")
                self.assertEqual(result.raw.tell(), 0)
                self.assertTrue(result.raw.closed)

    def test_credentials_and_non_http_urls_are_not_requested(self, send):
        self.assertEqual(
            link_check._check_url("https://u:p@example.org"), ("restricted", None)
        )
        for url in ["ftp://example.org", "https://[", "bad"]:
            self.assertEqual(link_check._check_url(url), ("failed", None))
        send.assert_not_called()

    def test_restrictions_and_temporary_failures_are_not_broken(self, send):
        for code, expected in [
            (401, "restricted"),
            (429, "restricted"),
            (503, "failed"),
        ]:
            send.return_value = response(code)
            self.assertEqual(
                link_check._check_url("https://example.com"), (expected, code)
            )
        send.side_effect = http_client.BlockedAddressError(
            "localhost", ipaddress.ip_address("127.0.0.1")
        )
        self.assertEqual(
            link_check._check_url("http://localhost"), ("restricted", None)
        )
        send.side_effect = requests.Timeout()
        self.assertEqual(link_check._check_url("https://example.org"), ("failed", None))


@override_settings(LD_DISABLE_BACKGROUND_TASKS=False)
class LinkCheckTaskTests(TestCase, BookmarkFactoryMixin, ImportTestMixin):
    def setUp(self):
        self.addCleanup(setattr, huey, "immediate", huey.immediate)
        huey.immediate = True
        self.check_url = self.enterContext(
            patch.object(link_check, "_check_url", return_value=("broken", 404))
        )
        self.bookmark = self.setup_bookmark()
        self.owned = Bookmark.objects.filter(owner=self.user)

    def test_batch_runs_after_commit_and_preserves_metadata(self):
        other = self.setup_bookmark(user=self.setup_superuser())
        old_modified = self.bookmark.date_modified
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(link_check.schedule_checks(self.owned), 1)
            self.assertEqual(link_check.schedule_checks(self.owned), 0)
            self.check_url.assert_not_called()
            self.bookmark.refresh_from_db()
            self.assertEqual(self.bookmark.link_status, "pending")
        self.check_url.assert_called_once_with(self.bookmark.url)
        self.bookmark.refresh_from_db()
        self.assertEqual(self.bookmark.link_status, "broken")
        self.assertEqual(self.bookmark.link_http_status, 404)
        self.assertIsNotNone(self.bookmark.link_checked_at)
        self.assertEqual(self.bookmark.date_modified, old_modified)
        other.refresh_from_db()
        self.assertEqual(other.link_status, "")

    @patch.object(link_check, "BATCH_SIZE", 1)
    def test_limit_and_pending_recovery(self):
        self.setup_bookmark()
        old = timezone.now() - timedelta(days=1)
        self.owned.filter(pk=self.bookmark.pk).update(
            link_status="pending", link_checked_at=old
        )
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(link_check.schedule_checks(self.owned.order_by("pk")), 1)
            link_check._check_link_task(self.bookmark.pk, old)
            self.check_url.assert_not_called()
        self.check_url.assert_called_once_with(self.bookmark.url)

    @override_settings(LD_DISABLE_BACKGROUND_TASKS=True)
    def test_disabled(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(link_check.schedule_checks(self.owned), 0)
        self.check_url.assert_not_called()
        self.bookmark.refresh_from_db()
        self.assertEqual(self.bookmark.link_status, "")

    def test_changed_url_during_check(self):
        def edit(url):
            with override_settings(LD_DISABLE_BACKGROUND_TASKS=True):
                self.bookmark.refresh_from_db()
                self.bookmark.url = "https://example.org/new"
                bookmarks.update_bookmark(self.bookmark, "", self.user)
            return "broken", 404

        self.check_url.side_effect = edit
        with self.captureOnCommitCallbacks(execute=True):
            link_check.schedule_checks(self.owned)
        self.bookmark.refresh_from_db()
        self.assertEqual(self.bookmark.url, "https://example.org/new")
        self.assertEqual(self.bookmark.link_status, "")
        self.assertIsNone(self.bookmark.link_checked_at)
        self.assertIsNone(self.bookmark.link_http_status)

    def test_reimporting_changed_url_clears_result(self):
        with self.captureOnCommitCallbacks(execute=True):
            link_check.schedule_checks(self.owned)
        with override_settings(LD_DISABLE_BACKGROUND_TASKS=True):
            for suffix, status in [("", "broken"), ("/", "")]:
                html = self.render_html(
                    [BookmarkHtmlTag(href=self.bookmark.url + suffix)]
                )
                importer.import_netscape_html(html, self.user)
                self.bookmark.refresh_from_db()
                self.assertEqual(self.bookmark.link_status, status)

    def test_deleted_before_execution(self):
        with self.captureOnCommitCallbacks(execute=True):
            link_check.schedule_checks(self.owned)
            self.bookmark.delete()
        self.check_url.assert_not_called()
