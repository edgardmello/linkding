from urllib.parse import urlencode

from django.test import TestCase
from django.urls import reverse

from bookmarks.models import BookmarkBundle
from bookmarks.tests.helpers import BookmarkFactoryMixin, HtmlTestMixin


class BundleNewViewTestCase(TestCase, BookmarkFactoryMixin, HtmlTestMixin):
    def setUp(self) -> None:
        user = self.get_or_create_test_user()
        self.client.force_login(user)

    def create_form_data(self, overrides=None):
        if overrides is None:
            overrides = {}
        form_data = {
            "name": "Test Bundle",
            "search": "test search",
            "any_tags": "tag1 tag2",
            "all_tags": "required-tag",
            "excluded_tags": "excluded-tag",
            "filter_unread": BookmarkBundle.FILTER_STATE_YES,
            "filter_shared": BookmarkBundle.FILTER_STATE_NO,
        }
        return {**form_data, **overrides}

    def test_should_create_new_bundle(self):
        form_data = self.create_form_data()

        response = self.client.post(reverse("linkding:bundles.new"), form_data)

        self.assertEqual(BookmarkBundle.objects.count(), 1)

        bundle = BookmarkBundle.objects.first()
        self.assertEqual(bundle.owner, self.user)
        self.assertEqual(bundle.name, form_data["name"])
        self.assertEqual(bundle.search, form_data["search"])
        self.assertEqual(bundle.any_tags, form_data["any_tags"])
        self.assertEqual(bundle.all_tags, form_data["all_tags"])
        self.assertEqual(bundle.excluded_tags, form_data["excluded_tags"])
        self.assertEqual(bundle.filter_unread, form_data["filter_unread"])
        self.assertEqual(bundle.filter_shared, form_data["filter_shared"])

        self.assertRedirects(response, reverse("linkding:bundles.index"))

    def test_should_increment_order_for_subsequent_bundles(self):
        # Create first bundle
        form_data_1 = self.create_form_data({"name": "Bundle 1"})
        self.client.post(reverse("linkding:bundles.new"), form_data_1)
        bundle1 = BookmarkBundle.objects.get(name="Bundle 1")
        self.assertEqual(bundle1.order, 0)

        # Create second bundle
        form_data_2 = self.create_form_data({"name": "Bundle 2"})
        self.client.post(reverse("linkding:bundles.new"), form_data_2)
        bundle2 = BookmarkBundle.objects.get(name="Bundle 2")
        self.assertEqual(bundle2.order, 1)

        # Create another bundle with a higher order
        self.setup_bundle(order=5)

        # Create third bundle
        form_data_3 = self.create_form_data({"name": "Bundle 3"})
        self.client.post(reverse("linkding:bundles.new"), form_data_3)
        bundle3 = BookmarkBundle.objects.get(name="Bundle 3")
        self.assertEqual(bundle3.order, 6)

    def test_incrementing_order_ignores_other_user_bookmark(self):
        other_user = self.setup_user()
        self.setup_bundle(user=other_user, order=10)

        form_data = self.create_form_data({"name": "Bundle 1"})
        self.client.post(reverse("linkding:bundles.new"), form_data)
        bundle1 = BookmarkBundle.objects.get(name="Bundle 1")
        self.assertEqual(bundle1.order, 0)

    def test_should_return_422_with_invalid_form(self):
        form_data = self.create_form_data({"name": ""})
        response = self.client.post(reverse("linkding:bundles.new"), form_data)
        self.assertEqual(response.status_code, 422)

    def test_should_prefill_form_from_search_query_parameters(self):
        query = "machine learning #python #ai"
        url = reverse("linkding:bundles.new") + "?" + urlencode({"q": query})
        response = self.client.get(url)

        soup = self.make_soup(response.content.decode())
        search_field = soup.select_one('input[name="search"]')
        all_tags_field = soup.select_one('ld-tag-autocomplete[input-name="all_tags"]')

        self.assertEqual(search_field.get("value"), "machine learning")
        self.assertEqual(all_tags_field.get("input-value"), "python ai")

    def test_should_keep_unread_and_warn_for_unsupported_special_search_commands(self):
        query = "python tutorial !untagged !unread"
        url = reverse("linkding:bundles.new") + "?" + urlencode({"q": query})
        response = self.client.get(url)

        soup = self.make_soup(response.content.decode())
        search_field = soup.select_one('input[name="search"]')
        all_tags_field = soup.select_one('ld-tag-autocomplete[input-name="all_tags"]')

        self.assertEqual(search_field.get("value"), "python tutorial")
        self.assertEqual(all_tags_field.get("input-value"), "")
        self.assertContains(response, "Some search conditions cannot be saved")
        self.assertEqual(response.context["form"]["filter_unread"].value(), "yes")

    def test_create_from_search_preserves_tag_alternatives_and_filters(self):
        home = self.setup_tag(name="home")
        python = self.setup_tag(name="python")
        match1 = self.setup_bookmark(tags=[home], unread=True)
        match2 = self.setup_bookmark(tags=[python], unread=True)
        self.setup_bookmark(tags=[home], unread=False)
        self.setup_bookmark(tags=[python], unread=True, shared=True)
        search = self.client.get(
            reverse("linkding:bookmarks.index"),
            {"q": "#home or #python", "unread": "yes", "shared": "no"},
        )
        soup = self.make_soup(search.content.decode())
        link = soup.select_one(f'a[href^="{reverse("linkding:bundles.new")}?"]')
        response = self.client.get(link["href"])
        form = response.context["form"]
        self.assertEqual(form["any_tags"].value(), "home python")
        self.assertFalse(form["all_tags"].value())
        self.assertFalse(form["search"].value())
        self.assertEqual(form["filter_unread"].value(), "yes")
        self.assertEqual(form["filter_shared"].value(), "no")
        self.assertContains(response, "Found 2 bookmarks matching this bundle")
        self.assertContains(response, match1.title)
        self.assertContains(response, match2.title)

    def test_mixed_boolean_search_does_not_turn_operators_into_required_terms(self):
        response = self.client.get(
            reverse("linkding:bundles.new"),
            {"q": "python and (#docs or #guide) not #old"},
        )
        form = response.context["form"]
        self.assertEqual(form["search"].value(), "python")
        self.assertEqual(form["any_tags"].value(), "docs guide")
        self.assertEqual(form["excluded_tags"].value(), "old")
        self.assertNotContains(response, "Some search conditions cannot be saved")

    def test_unsupported_disjunction_is_not_silently_converted_to_required_terms(self):
        response = self.client.get(
            reverse("linkding:bundles.new"), {"q": "python or rust"}
        )
        self.assertContains(response, "Some search conditions cannot be saved")
        self.assertFalse(response.context["form"]["search"].value())

    def test_invalid_search_length_does_not_break_preview(self):
        response = self.client.get(reverse("linkding:bundles.new"), {"q": "x" * 257})
        self.assertContains(response, "Check the bundle filters")

    def test_should_not_prefill_when_no_query_parameter(self):
        response = self.client.get(reverse("linkding:bundles.new"))

        soup = self.make_soup(response.content.decode())
        search_field = soup.select_one('input[name="search"]')
        all_tags_field = soup.select_one('ld-tag-autocomplete[input-name="all_tags"]')

        self.assertIsNone(search_field.get("value"))
        self.assertEqual(all_tags_field.get("input-value"), "")

    def test_should_not_prefill_when_editing_existing_bundle(self):
        bundle = self.setup_bundle(
            name="Existing Bundle", search="Tutorial", all_tags="java spring"
        )

        query = "machine learning #python #ai"
        url = (
            reverse("linkding:bundles.edit", args=[bundle.id])
            + "?"
            + urlencode({"q": query})
        )
        response = self.client.get(url)

        soup = self.make_soup(response.content.decode())
        search_field = soup.select_one('input[name="search"]')
        all_tags_field = soup.select_one('ld-tag-autocomplete[input-name="all_tags"]')

        self.assertEqual(search_field.get("value"), "Tutorial")
        self.assertEqual(all_tags_field.get("input-value"), "java spring")

    def test_should_show_correct_preview_with_prefilled_values(self):
        bundle_tag = self.setup_tag()
        bookmark1 = self.setup_bookmark(tags=[bundle_tag])
        bookmark2 = self.setup_bookmark()
        bookmark3 = self.setup_bookmark()

        query = "#" + bundle_tag.name
        url = reverse("linkding:bundles.new") + "?" + urlencode({"q": query})
        response = self.client.get(url)

        self.assertContains(response, "Found 1 bookmarks matching this bundle")
        self.assertContains(response, bookmark1.title)
        self.assertNotContains(response, bookmark2.title)
        self.assertNotContains(response, bookmark3.title)
