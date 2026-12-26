import { session } from "@hotwired/turbo";
import { debounce } from "./input.js";

// Keep the search control mounted so typing, selection and the mobile keyboard
// survive result updates. Use the same GET and server markup as pressing Enter.
export class LiveSearch {
  constructor(input) {
    this.input = input;
    this.page = input.closest("ld-bookmark-page");
    this.run = debounce(() => this.load(), 300);
    this.cancel = () => {
      this.run.cancel();
      this.request?.abort();
      this.page.removeAttribute("aria-busy");
    };
    document.addEventListener("turbo:before-visit", this.cancel);
    document.addEventListener("submit", this.cancel, true);
  }

  disconnect() {
    this.cancel();
    document.removeEventListener("turbo:before-visit", this.cancel);
    document.removeEventListener("submit", this.cancel, true);
  }

  schedule(composing = false) {
    this.cancel();
    this.page.querySelector("#search-error").hidden = true;
    if (!composing) this.run();
  }

  async load() {
    const url = new URL(location.pathname, location.origin);
    const params = new URLSearchParams(new FormData(this.input.form));
    if (!params.get("q")?.trim()) params.delete("q");
    url.search = params.toString();
    if (url.href === location.href) return;

    this.request = new AbortController();
    const { signal } = this.request;
    this.page.setAttribute("aria-busy", "true");
    try {
      const response = await fetch(url, { signal });
      if (!response.ok || response.redirected) throw new Error("Search failed");
      const html = await response.text();
      if (signal.aborted || !this.input.isConnected) return;
      const next = new DOMParser()
        .parseFromString(html, "text/html")
        .querySelector("ld-bookmark-page");
      if (!next) throw new Error("Missing results");
      this.render(next);
      // Keep Turbo's snapshot key aligned without adding a history entry per keystroke.
      session.history.replace(url);
      session.view.lastRenderedLocation = url;
      this.input
        .closest("ld-search-autocomplete")
        .setAttribute("input-value", this.input.value);
    } catch {
      if (!signal.aborted)
        this.page.querySelector("#search-error").hidden = false;
    } finally {
      if (!signal.aborted) this.page.removeAttribute("aria-busy");
    }
  }

  render(next) {
    const current = this.page;
    current.querySelector("#bookmark-count").textContent =
      next.querySelector("#bookmark-count").textContent;
    current.querySelector(".bookmark-actions").action =
      next.querySelector(".bookmark-actions").action;
    for (const selector of [
      "#search-context",
      "#bookmark-list-container",
      ".side-panel",
    ]) {
      current.querySelector(selector).replaceWith(next.querySelector(selector));
    }
    // On mobile the drawer temporarily owns the side panel's contents.
    const drawer = document.querySelector("ld-filter-drawer");
    if (drawer) {
      drawer.querySelector(".modal-body").replaceChildren();
      drawer.teleport();
    }
    const preferences = current.querySelector("#search_preferences");
    preferences.querySelector('input[name="q"]')?.remove();
    const query = next.querySelector('#search_preferences input[name="q"]');
    if (query) preferences.append(query);
    document.dispatchEvent(new CustomEvent("bookmark-list-updated"));
  }
}
