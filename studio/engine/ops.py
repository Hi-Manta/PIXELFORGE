"""Classical enhancement operations.

Each op has the signature  op(img_bgr, ctx, m, spec) -> (img_bgr, params, function_text)
where `m` is the freshly measured metrics of the *current* image, so parameters
adapt to what earlier steps already changed. An op may return params containing
"_skipped" (a reason string) when earlier steps made it unnecessary.
"""
import math

import cv2
import numpy as np
from PIL import Image, ImageEnhance, ImageFilter

from .analysis import proxy
from .imageio import to_pil


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


def _from_pil(im):
    return np.ascontiguousarray(cv2.cvtColor(np.asarray(im.convert("RGB")), cv2.COLOR_RGB2BGR))


def op_denoise(img, ctx, m, spec):
    I = ctx.I
    if spec["variant"] == "nlm":
        h = round(_clamp(m["noise"] * 0.9 * I, 2.0, 11.0), 2)
        hc = round(_clamp(h * 0.9, 2.0, 11.0), 2)
        out = cv2.fastNlMeansDenoisingColored(img, None, h, hc, 7, 21)
        params = {"h (luma strength)": h, "hColor (chroma strength)": hc,
                  "templateWindowSize": 7, "searchWindowSize": 21}
        func = f"cv2.fastNlMeansDenoisingColored(src, None, h={h}, hColor={hc}, templateWindowSize=7, searchWindowSize=21)"
        return out, params, func
    big = img.shape[0] * img.shape[1] > 12_000_000
    d = 5 if big else 7
    sigma_color = round(_clamp(18 + m["noise"] * 3.5 * I, 18, 70), 1)
    sigma_space = round(_clamp(d * 1.2, 3, 12), 1)
    out = cv2.bilateralFilter(img, d, sigma_color, sigma_space)
    params = {"diameter": d, "sigmaColor": sigma_color, "sigmaSpace": sigma_space}
    func = f"cv2.bilateralFilter(src, d={d}, sigmaColor={sigma_color}, sigmaSpace={sigma_space})"
    return out, params, func


def op_white_balance(img, ctx, m, spec):
    p = proxy(img)
    lab = cv2.cvtColor(p, cv2.COLOR_BGR2LAB)
    lmask = (lab[:, :, 0] > 40) & (lab[:, :, 0] < 230)
    if lmask.sum() < 200:
        return img, {"_skipped": "Not enough mid-tone pixels to estimate the illuminant"}, "skipped"
    chroma = np.hypot(lab[:, :, 1].astype(np.float32) - 128.0, lab[:, :, 2].astype(np.float32) - 128.0)
    sel = lmask & (chroma <= np.percentile(chroma[lmask], 15))
    means = np.array([p[:, :, c][sel].mean() for c in range(3)], dtype=np.float64)  # B, G, R
    raw = means.mean() / np.maximum(means, 1.0)
    strength = min(0.9, 0.6 * ctx.I)
    gain = 1.0 + (raw - 1.0) * strength
    gain = np.clip(gain, 0.7, 1.4)
    gain /= (0.114 * gain[0] + 0.587 * gain[1] + 0.299 * gain[2])  # keep luminance
    lut = np.clip(np.arange(256, dtype=np.float64)[:, None] * gain[None, :], 0, 255)
    lut = lut.round().astype(np.uint8).reshape(256, 1, 3)
    out = cv2.LUT(img, lut)
    params = {
        "gain R": round(float(gain[2]), 3), "gain G": round(float(gain[1]), 3), "gain B": round(float(gain[0]), 3),
        "correction strength": round(strength, 2), "pixels sampled": "least-colourful 15% of mid-tones",
    }
    func = "cv2.LUT(src, lut)  # per-channel gains from near-neutral pixels, luminance-normalised"
    return out, params, func


def op_levels(img, ctx, m, spec):
    lo, hi = m["p1"], m["p99"]
    if hi - lo < 30:
        return img, {"_skipped": "Histogram too narrow to stretch safely"}, "skipped"
    if hi - lo >= 215:
        return img, {"_skipped": "Tonal range already wide after earlier steps"}, "skipped"
    strength = round(min(1.0, 0.85 * ctx.I), 2)
    x = np.arange(256, dtype=np.float64)
    stretched = (x - lo) / float(hi - lo) * (249 - 6) + 6
    lut = np.clip((1 - strength) * x + strength * stretched, 0, 255).round().astype(np.uint8)
    out = cv2.LUT(img, lut)
    params = {"input black point (P1)": int(lo), "input white point (P99)": int(hi),
              "output range": "6 - 249", "strength": strength}
    func = f"cv2.LUT(src, lut)  # linear levels stretch {lo}-{hi} -> 6-249, strength {strength}"
    return out, params, func


def op_gamma(img, ctx, m, spec):
    cur = 0.5 * (m["mean"] + m["median"])
    if 95 <= cur <= 165:
        return img, {"_skipped": f"Brightness {cur:.0f} is already inside the target band after earlier steps"}, "skipped"
    target = 118.0
    cur_n = _clamp(cur / 255.0, 0.02, 0.98)
    gamma = math.log(target / 255.0) / math.log(cur_n)
    gamma = _clamp(1 + (gamma - 1) * min(ctx.I, 1.2), 0.5, 2.0)
    if abs(gamma - 1) < 0.04:
        return img, {"_skipped": "Computed gamma is within 0.04 of neutral"}, "skipped"
    x = np.arange(256, dtype=np.float64) / 255.0
    lut = np.clip(255.0 * np.power(x, gamma), 0, 255).round().astype(np.uint8)
    out = cv2.LUT(img, lut)
    g = round(gamma, 3)
    params = {"measured brightness": round(cur, 1), "target brightness": int(target), "gamma": g}
    func = f"cv2.LUT(src, lut)  # out = 255 * (in / 255) ** {g}"
    return out, params, func


def op_tone_curve(img, ctx, m, spec):
    sh = hi = 0.0
    if spec["shadows"]:
        sh = _clamp(0.30 + 0.04 * m["shadow_clip"] + (0.10 if m["p10"] < 25 else 0.0), 0.2, 0.8) * ctx.I
    if spec["highlights"]:
        hi = _clamp(0.25 + 0.04 * m["highlight_clip"] + (0.10 if m["p90"] > 245 else 0.0), 0.2, 0.7) * ctx.I
    sh, hi = round(min(sh, 0.9), 3), round(min(hi, 0.8), 3)
    if sh == 0 and hi == 0:
        return img, {"_skipped": "No shadow or highlight region needs adjustment"}, "skipped"
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    x = np.arange(256, dtype=np.float64) / 255.0
    delta = sh * 2.0 * x * (1 - x) ** 2 - hi * 2.0 * (1 - x) * x ** 2
    lut = np.clip((x + delta) * 255.0, 0, 255).round().astype(np.uint8)
    lab[:, :, 0] = cv2.LUT(lab[:, :, 0], lut)
    out = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
    params = {"shadow lift": sh, "highlight compression": hi, "channel": "L of CIELAB"}
    func = "cv2.LUT(L, lut) in LAB  # L' = L + s*2*L*(1-L)^2 - h*2*(1-L)*L^2"
    return out, params, func


def op_clahe(img, ctx, m, spec):
    base = 3.0 if m["std"] < 25 else 2.4 if m["std"] < 35 else 1.8
    clip = round(_clamp(base * ctx.I, 1.2, 4.5), 2)
    blend = round(_clamp(0.65 * ctx.I, 0.4, 0.9), 2)
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    L = lab[:, :, 0]
    L2 = cv2.createCLAHE(clipLimit=clip, tileGridSize=(8, 8)).apply(L)
    lab[:, :, 0] = cv2.addWeighted(L2, blend, L, 1 - blend, 0)
    out = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
    params = {"clipLimit": clip, "tileGridSize": "8 x 8", "blend with original": blend, "channel": "L of CIELAB"}
    func = f"cv2.createCLAHE(clipLimit={clip}, tileGridSize=(8, 8)).apply(L)  # blended {blend}"
    return out, params, func


def op_saturation(img, ctx, m, spec):
    s = m["saturation"]
    if s < 50:
        f = _clamp(72.0 / max(s, 15.0), 1.0, 1.7)
    elif s > 170:
        f = _clamp(150.0 / s, 0.75, 1.0)
    else:
        return img, {"_skipped": f"Saturation {s:.0f} is inside the target band after earlier steps"}, "skipped"
    f = round(_clamp(1 + (f - 1) * ctx.I, 0.7, 1.9), 3)
    out = _from_pil(ImageEnhance.Color(to_pil(img)).enhance(f))
    params = {"measured saturation": round(s, 1), "color factor": f}
    func = f"ImageEnhance.Color(image).enhance({f})"
    return out, params, func


def op_upscale(img, ctx, m, spec):
    h, w = img.shape[:2]
    scale = 2.0
    if max(h, w) * scale > 4096:
        scale = 4096.0 / max(h, w)
    if scale < 1.25:
        return img, {"_skipped": "Output would exceed the 4096 px limit"}, "skipped"
    size = (round(w * scale), round(h * scale))
    out = cv2.resize(img, size, interpolation=cv2.INTER_LANCZOS4)
    if ctx.alpha is not None:
        ctx.alpha = cv2.resize(ctx.alpha, size, interpolation=cv2.INTER_CUBIC)
    params = {"scale": round(scale, 2), "from": f"{w} x {h}", "to": f"{size[0]} x {size[1]}",
              "interpolation": "Lanczos (8x8 kernel)"}
    func = f"cv2.resize(src, ({size[0]}, {size[1]}), interpolation=cv2.INTER_LANCZOS4)"
    return out, params, func


def op_sharpen(img, ctx, m, spec):
    sharp = m["sharpness"]
    percent = 170 if sharp < 35 else 140 if sharp < 55 else 110 if sharp < 70 else 70
    percent = int(_clamp(percent * ctx.I, 40, 260))
    h, w = img.shape[:2]
    radius = _clamp(max(h, w) / 1800.0, 0.8, 2.2) * (1.8 if sharp < 15 else 1.4 if sharp < 30 else 1.0)
    radius = round(min(radius, 3.5), 2)
    out = _from_pil(to_pil(img).filter(ImageFilter.UnsharpMask(radius=radius, percent=percent, threshold=2)))
    params = {"measured sharpness index": round(sharp, 1), "radius (px)": radius,
              "amount (%)": percent, "threshold": 2}
    func = f"ImageFilter.UnsharpMask(radius={radius}, percent={percent}, threshold=2)"
    return out, params, func


OPS = {
    "denoise": op_denoise,
    "white_balance": op_white_balance,
    "levels": op_levels,
    "gamma": op_gamma,
    "tone_curve": op_tone_curve,
    "clahe": op_clahe,
    "saturation": op_saturation,
    "upscale": op_upscale,
    "sharpen": op_sharpen,
}
