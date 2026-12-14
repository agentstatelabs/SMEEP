#!/usr/bin/env python3
"""Check that every local file site/*.html refers to exists.

The site has no build step, so nothing else would notice a page pointing at
an image that was renamed or deleted. Run it as CI does:

    python3 scripts/check-site.py site
"""
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit


class Refs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.refs = []

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name in ("src", "href") and value:
                self.refs.append(value)


def local(ref):
    """The path part of a reference that points into the site, else None."""
    parts = urlsplit(ref)
    if parts.scheme or parts.netloc or not parts.path:
        return None  # absolute URL, mailto:, or a bare #fragment
    return parts.path


def main(root):
    root = Path(root)
    pages = sorted(root.rglob("*.html"))
    if not pages:
        print(f"no pages under {root}")
        return 1
    missing = []
    for page in pages:
        parser = Refs()
        parser.feed(page.read_text(encoding="utf-8"))
        for ref in parser.refs:
            path = local(ref)
            if path is None:
                continue
            target = (root / path.lstrip("/")) if path.startswith("/") else (page.parent / path)
            if target.is_dir():
                target = target / "index.html"
            if not target.exists():
                missing.append(f"{page.relative_to(root)}: {ref}")
    for m in missing:
        print(f"missing  {m}")
    print(f"checked {len(pages)} page(s): {len(missing)} missing reference(s)")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "site"))
