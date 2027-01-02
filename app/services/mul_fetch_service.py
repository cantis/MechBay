"""Read the unit list and card stats from the MUL in a visible Edge window.

The MUL rejects plain requests from the app, so pages are loaded in a real browser, one at a
time, and only when the user asks for it.
"""

from __future__ import annotations

import sys
import threading
from collections.abc import Generator
from contextlib import contextmanager
from importlib.util import find_spec
from typing import TYPE_CHECKING

import structlog

from . import mul_card_service, mul_import_service, mul_service

if TYPE_CHECKING:
    from playwright.sync_api import Page

logger = structlog.get_logger()

# Long enough for the user to get past a check the site may show in the window.
_TIMEOUT_MS = 60_000
# The same text the bookmarklet collects, without the ability names spelled out in span.an.
_READ_TOKENS = """heading => {
    const walker = document.createTreeWalker(heading.parentElement, NodeFilter.SHOW_TEXT);
    const tokens = [];
    while (walker.nextNode()) {
        if (walker.currentNode.parentElement.closest('.an')) continue;
        const token = walker.currentNode.textContent.trim();
        if (token) tokens.push(token);
    }
    return tokens;
}"""
# The site's own data files, bundled as mul_import_service expects them.
_READ_UNIT_LIST = """async () => {
    const get = async path => {
        const response = await fetch('/data/' + path, { signal: AbortSignal.timeout(120000) });
        if (!response.ok) throw new Error(`${path} returned ${response.status}`);
        const text = await response.text();
        // Not every data file is JSON; keep those as text.
        try { return JSON.parse(text); } catch { return text; }
    };
    const manifest = await get('manifest.json');
    const bundle = { manifest };
    for (const [key, file] of Object.entries(manifest.files)) bundle[key] = await get(file);
    return JSON.stringify(bundle);
}"""
_one_at_a_time = threading.Lock()


class FetchBusyError(RuntimeError):
    """Another fetch already has a browser window open."""


def is_available() -> bool:
    """Whether this install can open Edge to read a page."""
    return sys.platform == "win32" and find_spec("playwright") is not None


@contextmanager
def _edge_page(url: str, failure: str) -> Generator[Page]:
    """Open a page in a visible Edge window, which is closed afterwards."""
    from playwright.sync_api import Error, sync_playwright

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=False)
            try:
                page = browser.new_page()
                page.goto(url, timeout=_TIMEOUT_MS)
                yield page
            finally:
                browser.close()
    except Error as exc:
        logger.warning("mul_fetch_failed", url=url, error=str(exc))
        raise RuntimeError(failure) from exc


@contextmanager
def _only_fetch() -> Generator[None]:
    """Allow one browser window at a time, on installs that can open one."""
    if not is_available():
        raise RuntimeError("Fetching from the MUL needs MechBay running on Windows")
    if not _one_at_a_time.acquire(blocking=False):
        raise FetchBusyError("Another fetch is still running. Finish it first.")
    try:
        yield
    finally:
        _one_at_a_time.release()


def _read_page(url: str) -> list[str]:
    """Return the text of a unit page's stats block."""
    failure = (
        "Could not read the stats from the MUL. Wait a minute and try again, "
        "or paste or type them in."
    )
    with _edge_page(url, failure) as page:
        heading = page.locator("h3", has_text="Alpha Strike Stats").first
        heading.wait_for(timeout=_TIMEOUT_MS)
        return heading.evaluate(_READ_TOKENS)


def _read_unit_list() -> str:
    """Return the MUL's unit data as one JSON document."""
    failure = (
        "Could not download the unit list from the MUL. Wait a minute and try again, "
        "or import a data file."
    )
    with _edge_page(mul_service.MUL_SITE_URL, failure) as page:
        return page.evaluate(_READ_UNIT_LIST)


def fetch_card_stats(unit_id: str) -> mul_card_service.SavedCard:
    """Read one variant's stats from its MUL page and save them."""
    unit_id = mul_service.parse_unit_id(unit_id)
    mul_service.get_unit_snapshot(unit_id)  # Only open pages for units we know.
    url = mul_service.unit_page_url(unit_id)
    if not url:
        raise ValueError("This unit has no MUL page. Enter its stats by hand.")
    with _only_fetch():
        tokens = _read_page(url)
    return mul_card_service.save_tokens(unit_id, tokens)


def update_unit_list() -> mul_import_service.ImportResult:
    """Download the MUL's unit data and replace the local unit list with it."""
    with _only_fetch():
        bundle = _read_unit_list()
    return mul_import_service.import_bundle(bundle)
