"""Lossless PNG output normalization for the BP pipeline."""

import hashlib
import io
from pathlib import Path

from PIL import Image


def png_bytes(body: bytes) -> bytes:
    with Image.open(io.BytesIO(body)) as picture:
        picture.verify()
    with Image.open(io.BytesIO(body)) as picture:
        picture.load()
        if picture.format == "PNG":
            return body
        alpha = "A" in picture.getbands() or "transparency" in picture.info
        converted = picture.convert("RGBA" if alpha else "RGB")
        options = {key: picture.info[key] for key in ("icc_profile", "exif", "dpi") if picture.info.get(key)}
        # A CMYK profile cannot describe the converted RGB pixels.
        if picture.mode == "CMYK":
            options.pop("icc_profile", None)
        output = io.BytesIO()
        converted.save(output, format="PNG", optimize=True, **options)
        return output.getvalue()


def normalize_png(stage: Path, result: dict) -> dict:
    if not result.get("file"):
        return result
    relative = Path(result["file"])
    if relative.name != str(relative):
        raise ValueError("잘못된 이미지 파일명입니다.")
    source = stage / relative
    body = png_bytes(source.read_bytes())
    target = source.with_suffix(".png")
    if source != target or source.read_bytes() != body:
        target.write_bytes(body)
    with Image.open(io.BytesIO(body)) as picture:
        width, height = picture.size
    return {**result, "file": target.name, "sha256": hashlib.sha256(body).hexdigest(),
            "width": width, "height": height}
