"""Image quality analysis using only classical signal-processing measurements.

Every metric below is a plain formula over pixels (no machine learning):
histogram statistics, Laplacian variance, Immerkaer noise estimation,
LAB chroma offsets, JPEG 8x8 block-boundary ratios.
"""
import math

import cv2
import numpy as np

PROXY_SIDE = 1024      # long side used for tone/colour/sharpness statistics
CROP_SIDE = 1024       # full-resolution centre crop used for noise/blockiness


def proxy(img, max_side=PROXY_SIDE):
    h, w = img.shape[:2]
    s = max_side / float(max(h, w))
    if s >= 1.0:
        return img
    return cv2.resize(img, (max(1, round(w * s)), max(1, round(h * s))), interpolation=cv2.INTER_AREA)


def center_crop(img, size=CROP_SIDE, align=8):
    h, w = img.shape[:2]
    ch, cw = min(h, size), min(w, size)
    y0 = ((h - ch) // 2) // align * align
    x0 = ((w - cw) // 2) // align * align
    return img[y0:y0 + ch, x0:x0 + cw]


def estimate_noise(gray):
    """Immerkaer fast noise-sigma estimate, restricted to the flattest 40% of pixels."""
    g = gray.astype(np.float32)
    if g.shape[0] < 8 or g.shape[1] < 8:
        return 0.0
    kernel = np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], np.float32)
    conv = cv2.filter2D(g, cv2.CV_32F, kernel, borderType=cv2.BORDER_REFLECT)[1:-1, 1:-1]
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    mag = (np.abs(gx) + np.abs(gy))[1:-1, 1:-1]
    mask = mag <= np.percentile(mag, 40)
    if mask.sum() < 100:
        mask = np.ones_like(mask, dtype=bool)
    return float(np.abs(conv[mask]).mean() * math.sqrt(math.pi / 2.0) / 6.0)


def estimate_blockiness(gray):
    """Ratio of mean gradient at 8x8 block borders vs inside blocks (1.0 = no blocking)."""
    h, w = gray.shape
    if h < 64 or w < 64:
        return 1.0
    g = gray.astype(np.float32)
    dh = np.abs(np.diff(g, axis=1))
    dv = np.abs(np.diff(g, axis=0))
    cols = np.arange(w - 1) % 8 == 7
    rows = np.arange(h - 1) % 8 == 7
    rh = dh[:, cols].mean() / (dh[:, ~cols].mean() + 1e-6)
    rv = dv[rows, :].mean() / (dv[~rows, :].mean() + 1e-6)
    return float((rh + rv) / 2.0)


def _percentiles(hist, n, points):
    cdf = np.cumsum(hist)
    return [int(np.searchsorted(cdf, n * p / 100.0)) for p in points]


def sharpness_index(lap_var):
    """Map Laplacian variance (3x3-blurred proxy) to a 0-100 sharpness index."""
    return 100.0 * (1.0 - math.exp(-lap_var / 90.0))


def measure(bgr):
    """Return every raw metric the planner and the UI use."""
    p = proxy(bgr)
    gray = cv2.cvtColor(p, cv2.COLOR_BGR2GRAY)
    n = gray.size
    hist = np.bincount(gray.ravel(), minlength=256)

    p1, p10, p90, p99 = _percentiles(hist, n, (1, 10, 90, 99))
    mean = float(gray.mean())
    std = float(gray.std())
    median = float(_percentiles(hist, n, (50,))[0])

    # colour
    b, g, r = (p[:, :, i].astype(np.int16) for i in range(3))
    channel_gap = (np.abs(r - g).mean() + np.abs(g - b).mean() + np.abs(r - b).mean()) / 3.0
    is_gray = bool(channel_gap < 2.0)

    hsv = cv2.cvtColor(p, cv2.COLOR_BGR2HSV)
    vmask = hsv[:, :, 2] > 40
    saturation = float(hsv[:, :, 1][vmask].mean()) if vmask.any() else 0.0

    # Colour cast: look only at the least-colourful 15% of mid-tone pixels (probable neutrals).
    lab = cv2.cvtColor(p, cv2.COLOR_BGR2LAB)
    lmask = (lab[:, :, 0] > 40) & (lab[:, :, 0] < 230)
    a_mean = b_mean = 128.0
    cast = 0.0
    if lmask.sum() > 200 and not is_gray:
        chroma = np.hypot(lab[:, :, 1].astype(np.float32) - 128.0, lab[:, :, 2].astype(np.float32) - 128.0)
        thr = float(np.percentile(chroma[lmask], 15))
        sel = lmask & (chroma <= thr)
        if sel.sum() > 100 and thr < 45:
            a_mean = float(np.median(lab[:, :, 1][sel]))
            b_mean = float(np.median(lab[:, :, 2][sel]))
            cast = math.hypot(a_mean - 128.0, b_mean - 128.0)

    rg = (r - g).astype(np.float32)
    yb = 0.5 * (r + g).astype(np.float32) - b
    colorfulness = math.sqrt(rg.std() ** 2 + yb.std() ** 2) + 0.3 * math.sqrt(rg.mean() ** 2 + yb.mean() ** 2)

    # sharpness (noise-suppressed Laplacian variance)
    lap = cv2.Laplacian(cv2.GaussianBlur(gray, (3, 3), 0), cv2.CV_32F)
    lap_var = float(lap.var())

    # noise and blockiness at full resolution
    crop_gray = cv2.cvtColor(center_crop(bgr), cv2.COLOR_BGR2GRAY)
    noise = estimate_noise(crop_gray)
    blockiness = estimate_blockiness(crop_gray)

    return {
        "mean": round(mean, 2),
        "median": round(median, 2),
        "std": round(std, 2),
        "p1": p1, "p10": p10, "p90": p90, "p99": p99,
        "dynamic_range": p99 - p1,
        "shadow_clip": round(float(hist[:4].sum()) / n * 100, 3),
        "highlight_clip": round(float(hist[252:].sum()) / n * 100, 3),
        "saturation": round(saturation, 2),
        "is_grayscale": is_gray,
        "cast": round(cast, 2),
        "cast_a": round(a_mean - 128.0, 2),
        "cast_b": round(b_mean - 128.0, 2),
        "colorfulness": round(colorfulness, 2),
        "lap_var": round(lap_var, 2),
        "sharpness": round(sharpness_index(lap_var), 2),
        "noise": round(noise, 3),
        "blockiness": round(blockiness, 4),
    }


def histograms(bgr, bins=64):
    p = proxy(bgr, 768)
    gray = cv2.cvtColor(p, cv2.COLOR_BGR2GRAY)
    out = {}
    for key, ch in (("l", gray), ("r", p[:, :, 2]), ("g", p[:, :, 1]), ("b", p[:, :, 0])):
        h = np.bincount(ch.ravel(), minlength=256).reshape(bins, 256 // bins).sum(axis=1)
        out[key] = h.astype(np.float64)
    top = max(float(v.max()) for v in out.values()) or 1.0
    return {k: [int(round(x / top * 1000)) for x in v] for k, v in out.items()}


def _clamp(x, lo=0.0, hi=100.0):
    return max(lo, min(hi, x))


WEIGHTS = {
    "exposure": 0.20, "contrast": 0.17, "sharpness": 0.20, "noise": 0.15,
    "color": 0.12, "clipping": 0.08, "artifacts": 0.08,
}

LABELS = {
    "exposure": "Exposure", "contrast": "Contrast", "sharpness": "Sharpness", "noise": "Noise",
    "color": "Color", "clipping": "Clipping", "artifacts": "Compression",
}


def score(m):
    exposure = _clamp(100 - max(0.0, abs(m["mean"] - 118) - 18) * 1.5)
    contrast = _clamp(0.6 * min(100.0, m["std"] / 50 * 100) + 0.4 * min(100.0, m["dynamic_range"] / 210 * 100))
    sharp = _clamp(m["sharpness"])
    noise = _clamp(100 - max(0.0, m["noise"] - 1.5) * 10)
    if m["is_grayscale"]:
        color = 100.0
    else:
        cast_s = _clamp(100 - max(0.0, m["cast"] - 3) * 5)
        sat_s = _clamp(m["saturation"] / 75 * 100)
        if m["saturation"] > 150:
            sat_s = _clamp(100 - (m["saturation"] - 150) * 2)
        color = 0.6 * cast_s + 0.4 * sat_s
    clipping = _clamp(100 - (m["shadow_clip"] + m["highlight_clip"]) * 5)
    artifacts = _clamp(100 - max(0.0, m["blockiness"] - 1.03) * 500)
    parts = {
        "exposure": exposure, "contrast": contrast, "sharpness": sharp, "noise": noise,
        "color": color, "clipping": clipping, "artifacts": artifacts,
    }
    overall = sum(parts[k] * WEIGHTS[k] for k in parts)
    return {"overall": round(overall, 1), "parts": {k: round(v, 1) for k, v in parts.items()}}


def rating(overall):
    for limit, name in ((85, "Excellent"), (70, "Good"), (50, "Fair"), (30, "Poor")):
        if overall >= limit:
            return name
    return "Very poor"


def _severity(value, limits, higher_is_worse=True):
    """0 = none, 1 = minor, 2 = moderate, 3 = severe."""
    level = 0
    for i, lim in enumerate(limits, start=1):
        if (value >= lim) if higher_is_worse else (value <= lim):
            level = i
    return level


SEV = {1: "minor", 2: "moderate", 3: "severe"}


def detect_issues(m, width, height, upscale_below):
    issues = []

    def add(key, label, detail, level):
        if level:
            issues.append({"key": key, "label": label, "detail": detail, "severity": SEV[level], "level": level})

    mean = m["mean"]
    add("underexposed", "Underexposed", f"Mean brightness {mean:.0f}/255 (target 95-165)",
        0 if mean >= 95 else _severity(mean, (95, 75, 55), higher_is_worse=False) or 1)
    add("overexposed", "Overexposed", f"Mean brightness {mean:.0f}/255 (target 95-165)",
        0 if mean <= 165 else _severity(mean, (165, 180, 200)))
    add("low_contrast", "Low contrast", f"Luma deviation {m['std']:.1f}, tonal range {m['dynamic_range']}",
        0 if (m["std"] >= 42 and m["dynamic_range"] >= 170) else max(1, _severity(m["std"], (42, 35, 25), higher_is_worse=False)))
    sh = m["sharpness"]
    add("soft", "Soft or blurry", f"Sharpness index {sh:.0f}/100",
        0 if sh >= 55 else _severity(sh, (55, 35, 18), higher_is_worse=False) or 1)
    add("noisy", "Image noise", f"Estimated noise sigma {m['noise']:.1f}",
        _severity(m["noise"], (4.0, 6.5, 10.0)))
    if not m["is_grayscale"]:
        add("color_cast", "Color cast", f"Chroma offset {m['cast']:.1f} (a {m['cast_a']:+.1f}, b {m['cast_b']:+.1f})",
            _severity(m["cast"], (9, 14, 20)))
        add("muted", "Muted colors", f"Mean saturation {m['saturation']:.0f}/255",
            0 if m["saturation"] >= 50 else _severity(m["saturation"], (50, 38, 25), higher_is_worse=False) or 1)
        add("oversaturated", "Oversaturated", f"Mean saturation {m['saturation']:.0f}/255",
            _severity(m["saturation"], (170, 190, 210)))
    add("shadow_clip", "Crushed shadows", f"{m['shadow_clip']:.1f}% of pixels near pure black",
        _severity(m["shadow_clip"], (5.0, 10.0, 20.0)))
    add("highlight_clip", "Blown highlights", f"{m['highlight_clip']:.1f}% of pixels near pure white",
        _severity(m["highlight_clip"], (4.0, 10.0, 20.0)))
    add("blocky", "Compression artifacts", f"Block-edge ratio {m['blockiness']:.2f} (clean = 1.00)",
        _severity(m["blockiness"], (1.10, 1.20, 1.35)))
    longest = max(width, height)
    add("low_res", "Low resolution", f"{width} x {height} px (longest side below {upscale_below})",
        1 if longest < upscale_below else 0)
    return issues


def analyze(bgr, width, height, upscale_below):
    m = measure(bgr)
    s = score(m)
    return {
        "metrics": m,
        "scores": {**s, "rating": rating(s["overall"])},
        "issues": detect_issues(m, width, height, upscale_below),
        "width": width,
        "height": height,
        "megapixels": round(width * height / 1e6, 2),
    }
