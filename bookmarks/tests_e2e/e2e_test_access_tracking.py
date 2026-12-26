from django.urls import reverse
from playwright.sync_api import expect

from bookmarks.tests_e2e.helpers import LinkdingE2ETestCase


class AccessTrackingE2ETestCase(LinkdingE2ETestCase):
    def test_direct_links_and_suggestions_record_only_opens(self):
        profile = self.get_or_create_test_user().profile
        profile.enable_access_tracking = True
        profile.display_url = True
        profile.save()
        bookmark = self.setup_bookmark(
            title="Opening example", url="https://example.invalid/test"
        )
        page = self.open(reverse("linkding:bookmarks.index"))
        page.context.route(bookmark.url, lambda route: route.fulfill(body="Example"))
        endpoint = self.live_server_url + reverse("linkding:bookmarks.access")
        item = self.locate_bookmark(bookmark.title)
        link = item.locator(".title a")
        expect(link).to_have_attribute("href", bookmark.url)
        link.hover()
        bookmark.refresh_from_db()
        self.assertEqual(bookmark.access_count, 0)

        with page.expect_response(endpoint):
            link.click()
        with page.expect_response(endpoint):
            item.locator(".url-display").click(button="middle")
        page.get_by_role("searchbox").fill("Opening")
        with page.expect_response(endpoint):
            page.locator("ld-search-autocomplete .menu").get_by_text(
                bookmark.title
            ).click()
        details = self.open_details_modal(bookmark)
        expect(details).to_contain_text("(3 total)")
        with page.expect_response(endpoint):
            details.get_by_role("link", name=bookmark.url).click()
        bookmark.refresh_from_db()
        self.assertEqual(bookmark.access_count, 4)
