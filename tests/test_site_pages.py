"""tetragon.sh's pages: every file they load from the site exists, and every in-page link has its
target, so a renamed or deleted image can't ship as a broken frame."""

import re
from pathlib import Path

SITE = Path(__file__).resolve().parents[1] / "site"
PAGES = sorted(SITE.glob("*.html"))
CSS = SITE / "style.css"


def local_paths(text: str) -> set[str]:
    paths = set(re.findall(r'(?:src|href|poster)="(/[^"#?]*)"', text))
    for srcset in re.findall(r'srcset="([^"]+)"', text):
        paths.update(part.strip().split()[0] for part in srcset.split(","))
    paths.update(re.findall(r'url\("?(/[^")]+)"?\)', text))
    return {path for path in paths if path != "/"}


def test_every_file_the_pages_load_exists():
    assert PAGES, "no pages found"
    missing = []
    for source in [*PAGES, CSS]:
        for path in local_paths(source.read_text()):
            if not (SITE / path.lstrip("/")).is_file():
                missing.append(f"{source.name}: {path}")
    assert not missing, missing


def test_every_in_page_link_has_its_target():
    for page in PAGES:
        text = page.read_text()
        ids = set(re.findall(r'\bid="([^"]+)"', text))
        targets = set(re.findall(r'href="#([^"]+)"', text))
        targets |= set(re.findall(r'aria-(?:controls|labelledby)="([^"]+)"', text))
        assert targets <= ids, (page.name, sorted(targets - ids))
