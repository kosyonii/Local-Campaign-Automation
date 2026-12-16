"""Optional browser fallback using the public ThumbDownloader lookup form."""

from __future__ import annotations

from threading import Lock
from typing import Iterator
from urllib.parse import urlencode, urlsplit

from thumbnail_sources import Candidate, PublicClient, valid_url


_BROWSER_LOCK = Lock()
_LOOKUP = "https://www.thumbdownloader.com/ko/"
_WAIT_FOR_RESULT = r"""() => {
    const visible = el => !!el && el.getBoundingClientRect().width > 0
        && el.getBoundingClientRect().height > 0
        && getComputedStyle(el).visibility !== 'hidden';
    const challenge = Array.from(document.querySelectorAll(
        'iframe[src*="hcaptcha.com"], iframe[src*="challenges.cloudflare.com"], '
        + 'iframe[src*="recaptcha"]')).some(visible);
    const result = document.querySelector('#thumbnails');
    return challenge || (result && (
        !!result.querySelector('.itemwrap .item-img')
        || !!result.querySelector('.alert')
        || (result.innerText.trim() && !result.querySelector('#loader-animation'))
    ));
}"""
_READ_RESULT = r"""() => {
    const visible = el => !!el && el.getBoundingClientRect().width > 0
        && el.getBoundingClientRect().height > 0
        && getComputedStyle(el).visibility !== 'hidden';
    const challenge = Array.from(document.querySelectorAll(
        'iframe[src*="hcaptcha.com"], iframe[src*="challenges.cloudflare.com"], '
        + 'iframe[src*="recaptcha"]')).some(visible);
    const result = document.querySelector('#thumbnails');
    const images = result ? Array.from(result.querySelectorAll('.itemwrap .item-img'))
        .filter(img => !img.closest('#loader-animation'))
        .flatMap(img => [img.closest('a')?.href, img.currentSrc || img.src]) : [];
    return {challenge, images, message: result?.innerText.slice(0, 600) || document.title};
}"""


def _media_urls(values: list[str | None]) -> list[str]:
    """Keep actual result media, excluding data previews and the loading artwork."""
    result = []
    for value in values:
        if not value or not valid_url(value):
            continue
        parsed = urlsplit(value)
        host = (parsed.hostname or "").lower()
        if host in {"thumbdownloader.com", "www.thumbdownloader.com"} and (
            parsed.path.startswith("/assets/") or parsed.path.rstrip("/") in {"", "/ko"}
        ):
            continue
        if value not in result:
            result.append(value)
    return result


def fallback_candidates(url: str, client: PublicClient) -> Iterator[Candidate]:
    """Run ordinary page JavaScript; stop if a CAPTCHA needs user interaction.

    The service renders low-resolution data-URL previews for Instagram. The
    enclosing image link contains the full-size CDN URL and must be tried first.
    Each call uses an isolated browser context, never the user's browser profile.
    """
    if not valid_url(url):
        raise ValueError("Invalid HTTP(S) URL")
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError as exc:
        raise ValueError(
            "Browser fallback needs Playwright: python -m pip install playwright. "
            "Use installed Chrome/Edge or run: python -m playwright install chromium"
        ) from exc

    lookup_url = _LOOKUP + "?" + urlencode({"u": url})
    timeout_ms = max(60000, int(client.timeout * 1000))
    with _BROWSER_LOCK:
        try:
            with sync_playwright() as playwright:
                browser = None
                for channel in ("chrome", "msedge", None):
                    try:
                        options = {"headless": True}
                        if channel:
                            options["channel"] = channel
                        browser = playwright.chromium.launch(**options)
                        break
                    except Error:
                        continue
                if browser is None:
                    raise ValueError(
                        "No browser available for ThumbDownloader. Install Chrome/Edge "
                        "or run: python -m playwright install chromium"
                    )
                try:
                    page = browser.new_page(locale="ko-KR")
                    page.goto(lookup_url, wait_until="domcontentloaded", timeout=timeout_ms)
                    page.wait_for_function(_WAIT_FOR_RESULT, timeout=timeout_ms)
                    result = page.evaluate(_READ_RESULT)
                finally:
                    browser.close()
        except Error as exc:
            raise ValueError(f"ThumbDownloader browser lookup failed: {str(exc).splitlines()[0]}") from exc

    if result.get("challenge"):
        raise ValueError(f"ThumbDownloader requires an interactive CAPTCHA; open {lookup_url}")
    images = _media_urls(result.get("images") or [])
    if not images:
        message = " ".join(str(result.get("message") or "No thumbnail returned").split())
        raise ValueError(f"ThumbDownloader returned no image: {message[:300]}")
    for image_url in images:
        yield Candidate(image_url, "thumbdownloader")
