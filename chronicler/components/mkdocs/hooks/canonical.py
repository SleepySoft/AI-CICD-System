"""Keep canonical links public when the MkDocs dev server substitutes its bind URL."""
import os
from urllib.parse import urljoin


def on_page_context(context, *, page, **kwargs):
    public_url = os.environ.get("MKDOCS_SITE_URL")
    if public_url:
        page.canonical_url = urljoin(public_url, page.url)
    return context
