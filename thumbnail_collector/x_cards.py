"""Extract campaign images from X cards included in public syndication data."""

from __future__ import annotations

import json
from typing import Iterator
from urllib.parse import urlsplit

from thumbnail_sources import Candidate, original_x_image, valid_url


def _bindings(card: dict) -> dict:
    values = card.get("binding_values")
    if isinstance(values, dict):
        return values
    if isinstance(values, list):
        return {
            item["key"]: item.get("value")
            for item in values
            if isinstance(item, dict) and isinstance(item.get("key"), str)
        }
    return {}


def _unified_media(card: dict) -> Iterator[str]:
    entities = card.get("media_entities")
    if not isinstance(entities, dict):
        return
    objects = card.get("component_objects")
    objects = objects if isinstance(objects, dict) else {}
    components = card.get("components")
    components = components if isinstance(components, list) else list(objects)
    order = []
    for name in components:
        component = objects.get(name) if isinstance(name, str) else None
        if not isinstance(component, dict) or component.get("type") not in {
            "media", "swipeable_media", "video", "image",
        }:
            continue
        data = component.get("data")
        if not isinstance(data, dict):
            continue
        media_list = data.get("media_list")
        if isinstance(media_list, list):
            for item in media_list:
                media_id = item.get("id") if isinstance(item, dict) else item
                if isinstance(media_id, (str, int)):
                    order.append(str(media_id))
        for field in ("id", "media_id"):
            if isinstance(data.get(field), (str, int)):
                order.append(str(data[field]))
    # Entity maps are not ordered by slide position. Respect the component's
    # media_list first, then include any media lacking a display-order reference.
    order.extend(entities)
    visited = set()
    for media_id in order:
        if media_id in visited:
            continue
        visited.add(media_id)
        media = entities.get(media_id)
        if not isinstance(media, dict):
            continue
        value = media.get("media_url_https") or media.get("media_url")
        if isinstance(value, str):
            yield value


def _regular_images(bindings: dict) -> Iterator[str]:
    images = []
    for key, value in bindings.items():
        name = str(key).lower()
        if any(part in name for part in ("logo", "icon", "avatar", "profile")):
            continue
        if not isinstance(value, dict) or not isinstance(value.get("image_value"), dict):
            continue
        image = value["image_value"]
        url = image.get("url")
        if not isinstance(url, str):
            continue
        try:
            width, height = int(image.get("width", 0)), int(image.get("height", 0))
        except (TypeError, ValueError):
            width, height = 0, 0
        if width > 0 and height > 0 and max(width, height) < 160:
            continue
        quality = 3 if "original" in name or "full_size" in name else 2 if "large" in name else 1
        images.append((max(0, width) * max(0, height), quality, url))
    for _, _, url in sorted(images, key=lambda item: item[:2], reverse=True):
        yield url


def x_card_candidates(data: dict) -> Iterator[Candidate]:
    """Use only this post's card; never traverse author/quoted-post images."""
    card = data.get("card")
    if not isinstance(card, dict):
        return
    bindings = _bindings(card)
    unified = bindings.get("unified_card")
    values = []
    if isinstance(unified, dict) and isinstance(unified.get("string_value"), str):
        try:
            parsed = json.loads(unified["string_value"])
        except (ValueError, TypeError):
            parsed = None
        if isinstance(parsed, dict):
            values.extend(_unified_media(parsed))
    values.extend(_regular_images(bindings))
    seen = set()
    for value in values:
        if not valid_url(value):
            continue
        path = urlsplit(value).path.lower()
        if any(part in path for part in ("/profile_images/", "/profile_banners/")) or path.endswith(".svg"):
            continue
        value = original_x_image(value)
        if value not in seen:
            seen.add(value)
            yield Candidate(value, "x_card")
