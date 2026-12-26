from django.urls import reverse
from playwright.sync_api import expect

from bookmarks.tests_e2e.helpers import LinkdingE2ETestCase


class LibraryToolsBrowserTest(LinkdingE2ETestCase):
    def test_empty_and_undo_on_mobile(self):
        self.setup_bookmark(is_archived=True)
        self.setup_bookmark(is_archived=True)
        page = self.open(reverse("linkding:bookmarks.archived"))
        page.set_viewport_size({"width": 375, "height": 812})
        page.get_by_role("button", name="Empty archive").click()
        expect(page.get_by_role("alertdialog")).to_contain_text("Remove all 2")
        page.get_by_role("button", name="Cancel").click()
        expect(page.locator("[data-bookmark-id]")).to_have_count(2)
        page.get_by_role("button", name="Empty archive").click()
        page.get_by_role("button", name="Confirm").click()
        expect(page.locator("[data-bookmark-id]")).to_have_count(0)
        page.get_by_role("button", name="Undo").click()
        expect(page.locator("[data-bookmark-id]")).to_have_count(2)
        self.assertTrue(
            page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        )

    def test_pin_copy_and_remove(self):
        first = self.setup_bookmark(url="https://example.org/post?a=b&x=2")
        self.setup_bookmark()
        page = self.open(reverse("linkding:bookmarks.index"))
        page.context.grant_permissions(["clipboard-read", "clipboard-write"])
        row = page.locator(f'[data-bookmark-id="{first.pk}"]')
        row.get_by_title("Pin bookmark", exact=True).click()
        expect(page.locator("[data-bookmark-id]").first).to_have_attribute(
            "data-bookmark-id", str(first.pk)
        )
        row.get_by_title("Copy address").click()
        expect(row.get_by_title("Copy address")).to_have_text("Copied!")
        self.assertEqual(page.evaluate("navigator.clipboard.readText()"), first.url)
        row.get_by_role("button", name="Remove").click()
        page.get_by_role("button", name="Confirm").click()
        expect(row).to_have_count(0)
        page.get_by_role("button", name="Undo").click()
        expect(row.get_by_title("Unpin bookmark")).to_be_visible()
