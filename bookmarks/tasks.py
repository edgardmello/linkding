# Expose task modules to Huey Django extension
# noinspection PyUnusedImports
import bookmarks.services.tasks  # noqa: F401
from bookmarks.services import link_check, trash  # noqa: F401
