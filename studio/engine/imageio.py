"""Decoding and encoding with Pillow. Colour is handled as 8-bit sRGB."""
import io

import cv2
import numpy as np
from PIL import Image, ImageCms, ImageOps

Image.MAX_IMAGE_PIXELS = 120_000_000


class ImageRejected(Exception):
    """Raised for files PIXELFORGE refuses to process (shown to the user)."""


def inspect_upload(fileobj, allowed_formats, max_pixels):
    """Cheap header check for uploads. Returns (format, width, height)."""
    try:
        fileobj.seek(0)
        with Image.open(fileobj) as im:
            fmt, (w, h) = im.format, im.size
            im.verify()
    except Exception as exc:  # corrupt or not an image
        raise ImageRejected("This file is not a readable image.") from exc
    finally:
        fileobj.seek(0)
    if fmt not in allowed_formats:
        raise ImageRejected(f"{fmt or 'This'} images are not supported. Use JPEG, PNG, WebP, BMP or TIFF.")
    if w * h > max_pixels:
        raise ImageRejected(f"Image is {w * h / 1e6:.0f} MP. The limit is {max_pixels / 1e6:.0f} MP.")
    if w < 16 or h < 16:
        raise ImageRejected("Image is too small. Minimum size is 16 x 16 pixels.")
    return fmt, w, h


def decode(path):
    """Open an image and return (bgr uint8, alpha uint8|None, info dict)."""
    info = {}
    with Image.open(path) as im:
        info["format"] = im.format
        info["mode"] = im.mode
        im.load()
        before = im.size
        im = ImageOps.exif_transpose(im)
        info["exif_rotated"] = bool(im.size != before)
        icc = im.info.get("icc_profile")

        alpha = None
        if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            alpha = np.asarray(rgba.getchannel("A")).copy()
            if alpha.min() == 255:
                alpha = None
            im = rgba.convert("RGB")
        elif im.mode.startswith("I;16") or im.mode in ("I", "F"):
            arr = np.asarray(im).astype(np.float32)
            peak = max(float(arr.max()), 1.0)
            arr = arr / (65535.0 if peak > 255 else 255.0) * 255.0
            im = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).convert("RGB")
        else:
            im = im.convert("RGB")

        info["icc_converted"] = False
        if icc:
            try:
                src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
                dst = ImageCms.createProfile("sRGB")
                im = ImageCms.profileToProfile(im, src, dst, outputMode="RGB")
                info["icc_converted"] = True
            except Exception:
                info["icc_converted"] = False
        rgb = np.asarray(im)
    info["has_alpha"] = alpha is not None
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    return np.ascontiguousarray(bgr), alpha, info


def to_pil(bgr, alpha=None):
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    im = Image.fromarray(rgb)
    if alpha is not None:
        im = im.convert("RGBA")
        im.putalpha(Image.fromarray(alpha))
    return im


def encode_png(bgr, alpha=None):
    buf = io.BytesIO()
    to_pil(bgr, alpha).save(buf, format="PNG", compress_level=4)
    return buf.getvalue()


def encode_thumbnail(bgr, alpha=None, side=520):
    im = to_pil(bgr, alpha)
    if im.mode == "RGBA":
        bg = Image.new("RGB", im.size, (28, 32, 42))
        bg.paste(im, mask=im.getchannel("A"))
        im = bg
    im.thumbnail((side, side), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=84)
    return buf.getvalue()


def convert_bytes(png_path, fmt, quality=95):
    """Convert the stored enhanced PNG to the requested download format."""
    with Image.open(png_path) as im:
        im.load()
        buf = io.BytesIO()
        if fmt == "png":
            im.save(buf, format="PNG", compress_level=6)
            return buf.getvalue(), "image/png", "png"
        if fmt == "jpg":
            if im.mode == "RGBA":
                bg = Image.new("RGB", im.size, (255, 255, 255))
                bg.paste(im, mask=im.getchannel("A"))
                im = bg
            im.convert("RGB").save(buf, format="JPEG", quality=quality, subsampling=0, optimize=True)
            return buf.getvalue(), "image/jpeg", "jpg"
        if fmt == "webp":
            im.save(buf, format="WEBP", quality=quality, method=4)
            return buf.getvalue(), "image/webp", "webp"
    raise ValueError("unsupported format")


def browser_safe_bytes(path):
    """Re-encode formats browsers cannot display (BMP, TIFF) as PNG for preview."""
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        if im.mode not in ("RGB", "RGBA", "L"):
            im = im.convert("RGBA" if "A" in im.mode or "transparency" in im.info else "RGB")
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        return buf.getvalue()
