// Keep the original link and its target intact, even on a slow connection.
export function recordBookmarkAccess(bookmarkId) {
  const form = document.querySelector("form.bookmark-actions[data-access-url]");
  if (!form) return;

  const body = new FormData();
  body.set("csrfmiddlewaretoken", form.elements.csrfmiddlewaretoken.value);
  body.set("bookmark_id", bookmarkId);
  navigator.sendBeacon(form.dataset.accessUrl, body);
}

function onBookmarkClick(event) {
  if (event.defaultPrevented || event.button > 1) return;
  const link = event.target.closest("a[data-access-id]");
  if (link) recordBookmarkAccess(link.dataset.accessId);
}

document.addEventListener("click", onBookmarkClick);
document.addEventListener("auxclick", onBookmarkClick);
