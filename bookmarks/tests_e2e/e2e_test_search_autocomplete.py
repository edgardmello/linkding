import re

from django.urls import reverse
from playwright.sync_api import expect

from bookmarks.tests_e2e.helpers import LinkdingE2ETestCase


class SearchAutocompleteE2ETestCase(LinkdingE2ETestCase):
    def setUp(self) -> None:
        super().setUp()
        self.setup_bookmark(title="Python tutorial")
        self.setup_bookmark(title="Rust book")

    def locate_search_input(self):
        return self.page.get_by_placeholder("Search for words or #tags")

    def locate_suggestions(self):
        return self.page.locator("ld-search-autocomplete .menu")

    def test_bookmark_suggestions_respect_selected_bundle(self):
        self.setup_bookmark(title="Python book")
        bundle = self.setup_bundle(search="tutorial")
        self.open(reverse("linkding:bookmarks.index") + f"?bundle={bundle.id}")
        self.locate_search_input().fill("python")
        suggestions = self.locate_suggestions()
        expect(suggestions).to_contain_text("Python tutorial")
        expect(suggestions).not_to_contain_text("Python book")

    def test_ignores_slow_suggestions_for_previous_query(self):
        page = self.open(reverse("linkding:bookmarks.index"))
        search = self.locate_search_input()
        suggestions = self.locate_suggestions()

        # Hold the suggestions response for the first query
        previous_query = re.compile(r"/api/bookmarks/\?.*q=pyth")
        held_routes = []
        page.route(previous_query, lambda route: held_routes.append(route))

        with page.expect_request(previous_query):
            search.fill("pyth")
        search.fill("rust")
        expect(suggestions).to_contain_text("Rust book")

        # Let the response for the first query arrive after the newer one
        with page.expect_response(previous_query):
            held_routes[0].continue_()
        page.wait_for_timeout(timeout=1000)

        expect(suggestions).to_be_visible()
        expect(suggestions).to_contain_text("Rust book")
        expect(suggestions).not_to_contain_text("Python tutorial")

    def test_escape_does_not_reopen_suggestions(self):
        self.open(reverse("linkding:bookmarks.index"))
        search = self.locate_search_input()
        suggestions = self.locate_suggestions()

        search.fill("rust")
        search.press("Escape")
        self.page.wait_for_timeout(timeout=1000)

        expect(suggestions).not_to_be_visible()

    def test_blur_does_not_reopen_suggestions(self):
        self.open(reverse("linkding:bookmarks.index"))
        search = self.locate_search_input()
        suggestions = self.locate_suggestions()

        search.fill("rust")
        search.blur()
        self.page.wait_for_timeout(timeout=1000)

        expect(suggestions).not_to_be_visible()

    def test_live_search_and_clear_without_losing_focus(self):
        page = self.open(reverse("linkding:bookmarks.index") + "?page=2&sort=title_asc")
        page.set_viewport_size({"width": 375, "height": 812})
        search = self.locate_search_input()
        search.fill("rust")
        expect(page.locator("#bookmark-count")).to_have_text("(1)")
        expect(page.locator(".bookmark-list")).to_contain_text("Rust book")
        expect(search).to_be_focused()
        self.assertIn("q=rust", page.url)
        self.assertIn("sort=title_asc", page.url)
        self.assertNotIn("page=", page.url)
        expect(page.locator('#search_preferences input[name="q"]')).to_have_value(
            "rust"
        )
        search.fill("absent-result")
        expect(page.locator("#bookmark-count")).to_have_text("(0)")
        expect(search).to_be_focused()
        search.fill("")
        expect(page.locator("#bookmark-count")).to_have_text("(2)")
        self.assertNotIn("q=", page.url)
        expect(search).to_be_focused()

    def test_live_search_respects_bundle_and_actions(self):
        self.setup_bookmark(title="Python book")
        bundle = self.setup_bundle(search="tutorial")
        page = self.open(reverse("linkding:bookmarks.index") + f"?bundle={bundle.id}")
        search = self.locate_search_input()
        search.fill("rust")
        expect(page.locator("#bookmark-count")).to_have_text("(0)")
        search.fill("python")
        expect(page.locator(".bookmark-list")).to_contain_text("Python tutorial")
        expect(page.locator(".bookmark-list")).not_to_contain_text("Python book")
        search.press("Escape")
        expect(page.locator(".bookmark-actions")).to_have_attribute(
            "action", re.compile("q=python")
        )
        page.get_by_title("Pin bookmark", exact=True).click()
        expect(page.get_by_title("Unpin bookmark")).to_be_visible()
        expect(page.locator("#bookmark-count")).to_have_text("(1)")

    def test_live_search_archived_and_enter(self):
        self.setup_bookmark(title="Archived Python", is_archived=True)
        page = self.open(reverse("linkding:bookmarks.archived"))
        search = self.locate_search_input()
        search.fill("rust")
        expect(page.locator("#bookmark-count")).to_have_text("(0)")
        search.fill("python")
        search.press("Enter")
        expect(page.locator(".bookmark-list")).to_contain_text("Archived Python")
        expect(page.locator(".bookmark-list")).not_to_contain_text("Python tutorial")

    def test_live_search_cancels_old_request(self):
        path = reverse("linkding:bookmarks.index")
        page = self.open(path)
        search = self.locate_search_input()
        pending = []

        def intercept(route):
            if (
                route.request.resource_type == "fetch"
                and "/api/" not in route.request.url
                and "q=pyth" in route.request.url
            ):
                pending.append(route)
            else:
                route.continue_()

        page.route("**/*", intercept)
        with page.expect_request(
            lambda req: "/api/" not in req.url and "q=pyth" in req.url
        ):
            search.fill("pyth")
        search.fill("rust")
        expect(page.locator("#bookmark-count")).to_have_text("(1)")
        pending[0].continue_()
        expect(page.locator(".bookmark-list")).to_contain_text("Rust book")
        self.assertIn("q=rust", page.url)
        expect(page.locator("#search-error")).to_be_hidden()

    def test_live_search_network_error_and_retry(self):
        path = reverse("linkding:bookmarks.index")
        page = self.open(path)
        search = self.locate_search_input()
        page.route(
            re.compile(r"^" + re.escape(self.live_server_url + path) + r"\?q=rust"),
            lambda route: route.abort(),
            times=1,
        )
        search.fill("rust")
        expect(page.locator("#search-error")).to_be_visible()
        expect(page.locator("#bookmark-count")).to_have_text("(2)")
        search.press("Enter")
        expect(page.locator("#bookmark-count")).to_have_text("(1)")
        expect(page.locator("#search-error")).to_be_hidden()
