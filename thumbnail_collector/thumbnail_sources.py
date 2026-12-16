"""Public thumbnail resolvers. No video downloads or browser login required."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Iterator
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry


USER_AGENT = requests.utils.default_user_agent()


@dataclass(frozen=True)
class Candidate:
    url: str
    source: str
    # YouTube returns a 120x90 placeholder for some unavailable resolutions.
    min_width: int = 160
    origin_url: str = ""


def platform_for(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return "other"
    for platform, domains in {
        "x": ("x.com", "twitter.com"),
        "youtube": ("youtube.com", "youtu.be", "youtube-nocookie.com"),
        "instagram": ("instagram.com",),
        "tiktok": ("tiktok.com",),
    }.items():
        if any(host == domain or host.endswith("." + domain) for domain in domains):
            return platform
    return "other"


def valid_url(url: str) -> bool:
    if re.search(r"\s", url):
        return False
    try:
        parsed = urlsplit(url)
        return parsed.scheme in {"https", "http"} and bool(parsed.hostname)
    except ValueError:
        return False


class PageParser(HTMLParser):
    """Parse only media metadata, never arbitrary logos or profile pictures."""

    def __init__(self, body: str):
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, list[str]] = {}
        self.embedded_images: list[str] = []
        self.scripts: list[tuple[dict[str, str], str]] = []
        self._script: dict[str, str] | None = None
        self._script_text: list[str] = []
        self.feed(body)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta":
            key = (attrs.get("property") or attrs.get("name") or "").lower()
            value = attrs.get("content")
            if key and value:
                self.meta.setdefault(key, []).append(value)
        elif tag == "img" and "EmbeddedMediaImage" in (attrs.get("class") or "").split():
            if attrs.get("src"):
                self.embedded_images.append(attrs["src"])
        elif tag == "script":
            self._script, self._script_text = attrs, []

    def handle_data(self, data):
        if self._script is not None:
            self._script_text.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self._script is not None:
            self.scripts.append((self._script, "".join(self._script_text)))
            self._script = None

    def images(self, base_url: str) -> list[str]:
        values = self.embedded_images[:]
        for key in ("og:image:secure_url", "og:image", "twitter:image", "twitter:image:src"):
            values.extend(self.meta.get(key, []))
        return list(dict.fromkeys(urljoin(base_url, value) for value in values))


class PublicClient:
    def __init__(self, timeout: float = 15, retries: int = 1):
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.9"})
        retry = Retry(
            total=retries, backoff_factor=0.5, status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset({"GET", "HEAD"}), respect_retry_after_header=False,
        )
        self.session.mount("https://", HTTPAdapter(max_retries=retry))
        self.session.mount("http://", HTTPAdapter(max_retries=retry))

    def close(self):
        self.session.close()

    def get(self, url: str, *, params=None, max_bytes=12 * 1024 * 1024, referer=None):
        if not valid_url(url):
            raise ValueError("Invalid HTTP(S) URL")
        with self.session.get(
            url, params=params, timeout=(self.timeout, self.timeout), stream=True,
            headers={"Referer": referer} if referer else None,
        ) as response:
            response.raise_for_status()
            parts, size = [], 0
            for chunk in response.iter_content(64 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise ValueError(f"Response exceeds {max_bytes} bytes")
                parts.append(chunk)
            return b"".join(parts), response.headers, response.url

    def json(self, url: str, **kwargs):
        body, _, _ = self.get(url, **kwargs)
        return json.loads(body)

    def page(self, url: str):
        body, _, final_url = self.get(url)
        return PageParser(body.decode("utf-8", errors="replace")), final_url


def youtube_candidates(url: str) -> Iterator[Candidate]:
    parsed = urlsplit(url)
    parts = parsed.path.strip("/").split("/")
    if (parsed.hostname or "").removeprefix("www.") == "youtu.be":
        video_id = parts[0]
    elif len(parts) > 1 and parts[0] in {"shorts", "embed", "live"}:
        video_id = parts[1]
    else:
        video_id = parse_qs(parsed.query).get("v", [""])[0]
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise ValueError("YouTube video ID not found")
    for quality in ("maxresdefault", "sddefault", "hqdefault", "mqdefault"):
        yield Candidate(f"https://i.ytimg.com/vi/{video_id}/{quality}.jpg", "youtube_cdn")


def original_x_image(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.hostname == "pbs.twimg.com" and parsed.path.startswith("/media/"):
        params = parse_qs(parsed.query)
        path = re.sub(r":(?:small|medium|large|orig)$", "", parsed.path)
        extension = path.rsplit(".", 1)
        if len(extension) == 2 and extension[1].lower() in {"jpg", "jpeg", "png", "webp"}:
            path = extension[0]
            params["format"] = [extension[1]]
        params["name"] = ["orig"]
        return urlunsplit((parsed.scheme, parsed.netloc, path, urlencode(params, doseq=True), ""))
    return url


def x_candidates(url: str, client: PublicClient) -> Iterator[Candidate]:
    match = re.search(r"/status(?:es)?/(\d+)", urlsplit(url).path)
    if not match:
        raise ValueError("X post ID not found")
    data = client.json(
        "https://cdn.syndication.twimg.com/tweet-result",
        params={"id": match[1], "lang": "en", "token": "0"},
    )
    if str(data.get("id_str", "")) != match[1]:
        raise ValueError("X post unavailable from public syndication")
    own = list(_own_x_candidates(data))
    yield from own
    # An otherwise text-only quote displays the quoted campaign's media.
    # Keep its provenance explicit and never replace available own-post media.
    if not own:
        quoted = data.get("quoted_tweet")
        if isinstance(quoted, dict) and re.fullmatch(r"\d+", str(quoted.get("id_str", ""))):
            origin = f"https://x.com/i/status/{quoted['id_str']}"
            for candidate in _own_x_candidates(quoted):
                yield Candidate(candidate.url, "x_quoted_post", candidate.min_width, origin)


def _own_x_candidates(data: dict) -> Iterator[Candidate]:
    for media in data.get("mediaDetails", []):
        image_url = media.get("media_url_https")
        if image_url:
            yield Candidate(original_x_image(image_url), "x_syndication")
    for media in data.get("photos", []):
        if media.get("url"):
            yield Candidate(original_x_image(media["url"]), "x_syndication")
    if (data.get("video") or {}).get("poster"):
        yield Candidate(data["video"]["poster"], "x_syndication")
    from x_cards import x_card_candidates
    yield from x_card_candidates(data)


def instagram_candidates(url: str, client: PublicClient, errors: list[str]) -> Iterator[Candidate]:
    # The embed image is often larger than og:image on the ordinary page.
    base = urlunsplit((*urlsplit(url)[:2], urlsplit(url).path.rstrip("/") + "/", "", ""))
    for target, source in ((base + "embed/", "instagram_embed"), (base, "instagram_meta")):
        try:
            page, final_url = client.page(target)
            if any(part in urlsplit(final_url).path.lower() for part in ("/accounts/", "/challenge/")):
                errors.append(f"{source}: Instagram requires login or verification")
                continue
            for image_url in page.images(final_url):
                host = urlsplit(image_url).hostname or ""
                # Instagram login pages have their own OG image; reject those.
                if (host.endswith(".cdninstagram.com") or host.endswith(".fbcdn.net")) and "/rsrc.php/" not in image_url:
                    yield Candidate(image_url, source)
        except (requests.RequestException, ValueError) as exc:
            errors.append(f"{source}: {exc}")


def tiktok_candidates(url: str, client: PublicClient, errors: list[str]) -> Iterator[Candidate]:
    try:
        data = client.json("https://www.tiktok.com/oembed", params={"url": url})
        if data.get("thumbnail_url"):
            yield Candidate(data["thumbnail_url"], "tiktok_oembed")
    except (requests.RequestException, ValueError) as exc:
        errors.append(f"tiktok_oembed: {exc}")
    page, final_url = client.page(url)
    post_id = re.search(r"/video/(\d+)", urlsplit(url).path)
    for attrs, raw in page.scripts:
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if attrs.get("id") == "__UNIVERSAL_DATA_FOR_REHYDRATION__":
            item = data.get("__DEFAULT_SCOPE__", {}).get("webapp.video-detail", {}).get("itemInfo", {}).get("itemStruct", {})
        elif attrs.get("id") == "SIGI_STATE" and post_id:
            item = data.get("ItemModule", {}).get(post_id[1], {})
        else:
            continue
        if post_id and str(item.get("id", "")) == post_id[1]:
            for key in ("originCover", "cover", "dynamicCover"):
                if (item.get("video") or {}).get(key):
                    yield Candidate(item["video"][key], "tiktok_page")
    for image_url in page.images(final_url):
        if any(domain in (urlsplit(image_url).hostname or "") for domain in ("tiktokcdn", "tiktokv", "byteoversea", "ibytedtos")):
            yield Candidate(image_url, "tiktok_meta")


def candidates_for(url: str, client: PublicClient, errors: list[str], *, use_fallback=True) -> Iterator[Candidate]:
    """Lazily try a fallback when earlier images could not be downloaded."""
    platform = platform_for(url)
    seen: set[str] = set()
    try:
        if platform == "youtube":
            candidates = youtube_candidates(url)
        elif platform == "x":
            candidates = x_candidates(url, client)
        elif platform == "instagram":
            candidates = instagram_candidates(url, client, errors)
        elif platform == "tiktok":
            candidates = tiktok_candidates(url, client, errors)
        else:
            page, final_url = client.page(url)
            candidates = (Candidate(value, "page_meta") for value in page.images(final_url))
        for candidate in candidates:
            if valid_url(candidate.url) and candidate.url not in seen:
                seen.add(candidate.url)
                yield candidate
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as exc:
        errors.append(f"{platform}: {exc}")
    if use_fallback:
        try:
            from thumbdownloader import fallback_candidates
            for candidate in fallback_candidates(url, client):
                if valid_url(candidate.url) and candidate.url not in seen:
                    seen.add(candidate.url)
                    yield candidate
        except (requests.RequestException, ValueError, KeyError, TypeError, RuntimeError, AttributeError) as exc:
            errors.append(f"thumbdownloader: {exc}")
