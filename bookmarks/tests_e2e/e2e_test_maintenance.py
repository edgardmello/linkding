from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse
from playwright.sync_api import expect

from bookmarks.services import link_check, website_loader
from bookmarks.tests_e2e.helpers import LinkdingE2ETestCase


class MaintenanceE2ETestCase(LinkdingE2ETestCase):
    @patch.object(website_loader, "load_website_metadata")
    def test_review_suggestions_do_not_overwrite_unsaved_fields(self, load):
        load.return_value.to_dict.return_value = {"title": "Site", "description": ""}
        saved = self.setup_bookmark(url="https://example.org/article?fbclid=123")
        page = self.open(reverse("linkding:bookmarks.new"))
        field = page.get_by_label("URL", exact=True)
        title = page.get_by_label("Title", exact=True)
        title.fill("My title")
        field.fill("https://example.org/article")
        review = page.get_by_role("link", name="Review bookmark")
        expect(review).to_have_attribute(
            "href", reverse("linkding:bookmarks.index") + f"?details={saved.pk}"
        )
        clean = page.get_by_role("button", name="Remove tracking parameters")
        expect(clean).not_to_be_visible()
        field.fill("https://example.org/article?id=2&utm_source=news#p")
        clean.click()
        expect(field).to_have_value("https://example.org/article?id=2#p")
        expect(review).not_to_be_visible()
        expect(title).to_have_value("My title")

    @override_settings(LD_DISABLE_BACKGROUND_TASKS=False)
    @patch.object(link_check, "_enqueue")
    def test_mobile_cleanup_and_explicit_checks(self, enqueue):
        item = self.setup_bookmark(url="https://example.org/?fbclid=abc")
        page = self.open(reverse("linkding:bookmarks.index"))
        page.set_viewport_size({"width": 375, "height": 812})
        page.get_by_title("Bulk edit").click()
        self.locate_bulk_edit_select_all().click()
        expect(page.get_by_role("button", name="Execute")).to_be_enabled()
        page.get_by_role("button", name="Navigation menu").click()
        page.get_by_role("link", name="Bookmark maintenance").click()
        page.get_by_role("link", name="URL cleanup").click()
        page.get_by_role("button", name="Apply").click()
        expect(page.get_by_role("alert")).to_contain_text("Tracking parameters removed")
        item.refresh_from_db()
        self.assertEqual(item.url, "https://example.org/")
        page.get_by_role("link", name="Link checks").click()
        button = page.get_by_role("button", name="Check this page")
        expect(button).to_be_visible()
        enqueue.assert_not_called()
        button.click()
        expect(page.get_by_role("alert")).to_contain_text("Queued 1 link check.")
        self.assertEqual(enqueue.call_args.args[0], [item.pk])
        self.assertTrue(
            page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        )

    def test_bulk_cleanup_and_keep_choice(self):
        for i in range(26):
            self.setup_bookmark(url=f"https://example.org/{i}?utm_source=one")
        url = reverse("linkding:settings.maintenance")
        page = self.open(url + "?tab=tracking")
        page.set_viewport_size({"width": 375, "height": 812})
        page.get_by_label("Select page").check()
        expect(page.locator("[data-count]")).to_have_text("25 selected")
        page.get_by_label("Select all").check()
        expect(page.locator("[data-count]")).to_have_text("26 selected")
        page.get_by_role("button", name="Clean selected").click()
        page.get_by_role("button", name="Confirm").click()
        expect(page.get_by_role("alert")).to_contain_text("Cleaned 26 URLs")
        copy = self.setup_bookmark(url="https://example.org/0?fbclid=x")
        page.get_by_role("link", name="Duplicates").click()
        page.get_by_label("Select all").check()
        page.get_by_label("Keep").last.check()
        page.get_by_role("button", name="Archive copies").click()
        page.get_by_role("button", name="Confirm").click()
        expect(page.get_by_role("alert")).to_contain_text("Archived 1 duplicate")
        copy.refresh_from_db()
        self.assertFalse(copy.is_archived)

    @override_settings(LD_DISABLE_BACKGROUND_TASKS=False)
    def test_archive_selected_broken_link(self):
        broken = self.setup_bookmark()
        broken.link_status = "broken"
        broken.link_http_status = 404
        broken.save(update_fields=["link_status", "link_http_status"])
        self.setup_bookmark()
        page = self.open(reverse("linkding:settings.maintenance") + "?tab=checks")
        page.set_viewport_size({"width": 375, "height": 812})
        page.get_by_label("Select all").check()
        page.locator("input[name=selected]:not([data-broken])").uncheck()
        expect(page.locator("[data-count]")).to_have_text("1 selected")
        page.get_by_role("button", name="Archive broken").click()
        page.get_by_role("button", name="Confirm").click()
        expect(page.get_by_role("alert")).to_contain_text("Archived 1 broken link")
        broken.refresh_from_db()
        self.assertTrue(broken.is_archived)
        self.assertTrue(
            page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        )
