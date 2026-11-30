"""Rule-based planner: turns measurements into an ordered list of classical algorithms.

No learning is involved. Each rule compares one measured number with a fixed
threshold. Every rule outcome (triggered or not) is returned as a "decision" so
the UI can show exactly why each algorithm was or was not selected.
"""
from .analysis import SEV

INTENSITY = {"subtle": 0.65, "balanced": 1.0, "strong": 1.4}

# Steps that always run, in order. The UI uses these to draw the full pipeline up front.
PRE_STEPS = [
    {"key": "decode", "name": "Decode and normalise", "category": "system",
     "library": "Pillow + NumPy + OpenCV",
     "algorithm": "Open the file, apply EXIF orientation, convert any colour profile to sRGB, flatten to 8-bit RGB and hand the array to OpenCV as BGR."},
    {"key": "analyze", "name": "Analyse image quality", "category": "system",
     "library": "OpenCV + NumPy",
     "algorithm": "Measure brightness, contrast, tonal range, clipping, saturation, colour cast (CIELAB), sharpness (Laplacian variance), noise (Immerkaer estimator) and JPEG blockiness. Combine them into a 0-100 quality score."},
    {"key": "plan", "name": "Select algorithms", "category": "system",
     "library": "Python rule engine (no ML)",
     "algorithm": "Compare each measured value with a fixed threshold. Triggered rules add an algorithm to the pipeline. Parameters are computed from the measured values."},
]
POST_STEPS = [
    {"key": "verify", "name": "Re-analyse output", "category": "system",
     "library": "OpenCV + NumPy",
     "algorithm": "Run the same analysis on the enhanced pixels to report the real quality change."},
    {"key": "encode", "name": "Encode and store", "category": "system",
     "library": "Pillow",
     "algorithm": "Write a lossless PNG of the result and a JPEG thumbnail. Metadata is not copied to the output."},
]

OP_META = {
    "white_balance": ("White balance", "color", "NumPy + OpenCV (cv2.LUT)",
                      "Near-neutral gray-world: the least-colourful mid-tone pixels are assumed gray, and per-channel gains that make them gray are applied through a lookup table, partially, with luminance preserved.",
                      ("cast", "Color cast", "lower")),
    "levels": ("Levels stretch", "tone", "NumPy + OpenCV (cv2.LUT)",
               "Map the 1st-99th percentile of luma to nearly the full 0-255 range using a linear lookup table.",
               ("dynamic_range", "Tonal range (P1-P99)", "higher")),
    "gamma": ("Gamma correction", "tone", "NumPy + OpenCV (cv2.LUT)",
              "Power-law curve out = in^gamma. Gamma is solved so the measured mean brightness moves to a mid target.",
              ("mean", "Mean brightness", "target")),
    "clahe": ("CLAHE local contrast", "tone", "OpenCV (cv2.createCLAHE)",
              "Contrast Limited Adaptive Histogram Equalisation on CIELAB lightness, in 8x8 tiles, blended with the original lightness to avoid over-processing.",
              ("std", "Contrast (luma deviation)", "higher")),
    "saturation": ("Saturation adjust", "color", "Pillow (ImageEnhance.Color)",
                   "Blend between the grayscale image and the colour image by a measured factor.",
                   ("saturation", "Mean saturation", "target")),
    "upscale": ("Lanczos upscale", "geometry", "OpenCV (cv2.resize, INTER_LANCZOS4)",
                "Windowed-sinc resampling with an 8x8 neighbourhood. Doubles pixel dimensions with fewer ringing artifacts than bicubic.",
                ("resolution", "Resolution", "higher")),
    "sharpen": ("Unsharp mask", "detail", "Pillow (ImageFilter.UnsharpMask)",
                "Subtract a Gaussian-blurred copy to isolate edges, then add the scaled difference back. Amount depends on measured softness.",
                ("sharpness", "Sharpness index", "higher")),
}


def _spec(key, reason, **extra):
    name, cat, lib, algo, (ek, el, eb) = OP_META[key]
    return {"key": key, "name": name, "category": cat, "library": lib, "algorithm": algo,
            "reason": reason, "effect": {"key": ek, "label": el, "better": eb}, **extra}


def build_plan(m, issues, ctx, width, height):
    """Return (plan_specs, decisions)."""
    plan, decisions = [], []
    mp = width * height

    def decide(label, value, threshold, triggered, action):
        decisions.append({"label": label, "value": value, "threshold": threshold,
                          "triggered": bool(triggered), "action": action})

    gray = m["is_grayscale"]

    # 1. noise / compression artifacts
    noisy = m["noise"] > 4.0
    blocky = m["blockiness"] > 1.10
    decide("Noise", f"sigma {m['noise']:.1f}", "above 4.0", noisy,
           "Denoise" if noisy else "None")
    decide("JPEG blocking", f"ratio {m['blockiness']:.2f}", "above 1.10", blocky,
           "Edge-preserving smoothing" if blocky else "None")
    if noisy or blocky:
        parts = []
        if noisy:
            parts.append(f"noise sigma {m['noise']:.1f} is above 4.0")
        if blocky:
            parts.append(f"block-edge ratio {m['blockiness']:.2f} is above 1.10")
        if noisy and mp <= ctx.nlm_max_pixels:
            spec = _spec_denoise("nlm", f"{' and '.join(parts).capitalize()}. Image is {mp / 1e6:.1f} MP, small enough for non-local means.")
        elif noisy:
            spec = _spec_denoise("bilateral", f"{' and '.join(parts).capitalize()}. Image is {mp / 1e6:.1f} MP, above the {ctx.nlm_max_pixels / 1e6:.0f} MP non-local means limit, so the faster bilateral filter is used.")
        else:
            spec = _spec_denoise("bilateral", f"{' and '.join(parts).capitalize()}. Mild edge-preserving smoothing hides block edges.")
        plan.append(spec)

    # 2. colour cast
    cast = (not gray) and m["cast"] >= 9
    decide("Color cast", "none (grayscale)" if gray else f"{m['cast']:.1f} chroma offset", "9.0 or more", cast,
           "Near-neutral white balance" if cast else "None")
    if cast:
        plan.append(_spec("white_balance", f"CIELAB chroma offset {m['cast']:.1f} (a {m['cast_a']:+.1f}, b {m['cast_b']:+.1f}) is at or above 9."))

    # 3. tonal range
    narrow = m["dynamic_range"] < 200
    decide("Tonal range", f"{m['dynamic_range']} levels (P1-P99)", "below 200", narrow,
           "Levels stretch" if narrow else "None")
    if narrow:
        plan.append(_spec("levels", f"Tonal range {m['p1']}-{m['p99']} uses only {m['dynamic_range']} of 255 levels."))

    # 4. exposure
    off = m["mean"] < 95 or m["mean"] > 165
    decide("Exposure", f"mean {m['mean']:.0f}", "outside 95-165", off,
           ("Brighten with gamma" if m["mean"] < 95 else "Darken with gamma") if off else "None")
    if off:
        word = "dark" if m["mean"] < 95 else "bright"
        plan.append(_spec("gamma", f"Mean brightness {m['mean']:.0f}/255 is too {word} (target band 95-165)."))

    # 5. shadows / highlights
    shadows = (m["shadow_clip"] >= 5.0 or m["p10"] < 20) and m["median"] < 100
    highlights = (m["highlight_clip"] >= 4.0 or m["p90"] > 248) and m["median"] > 140
    decide("Shadows", f"{m['shadow_clip']:.1f}% near black, P10 = {m['p10']}", "(5.0% or P10 below 20) and median below 100", shadows,
           "Lift shadows" if shadows else "None")
    decide("Highlights", f"{m['highlight_clip']:.1f}% near white, P90 = {m['p90']}", "(4.0% or P90 above 248) and median above 140", highlights,
           "Compress highlights" if highlights else "None")
    if shadows or highlights:
        bits = []
        if shadows:
            bits.append(f"shadows are crushed ({m['shadow_clip']:.1f}% near black, P10 {m['p10']})")
        if highlights:
            bits.append(f"highlights are hot ({m['highlight_clip']:.1f}% near white, P90 {m['p90']})")
        name, cat, lib = "Shadow/highlight curve", "tone", "OpenCV (cv2.cvtColor LAB + cv2.LUT) + NumPy"
        algo = ("Apply a smooth S-shaped correction to CIELAB lightness. A bump term lifts dark tones and a mirrored term pulls bright tones down. "
                "Pixels that are already pure black or white hold no detail and cannot be recovered.")
        eff = ("p10", "Shadow level (P10)", "higher") if shadows else ("p90", "Highlight level (P90)", "lower")
        plan.append({"key": "tone_curve", "name": name, "category": cat, "library": lib, "algorithm": algo,
                     "reason": (" and ".join(bits)).capitalize() + ".",
                     "effect": {"key": eff[0], "label": eff[1], "better": eff[2]},
                     "shadows": shadows, "highlights": highlights})

    # 6. contrast
    low_c = m["std"] < 42
    decide("Contrast", f"luma deviation {m['std']:.1f}", "below 42", low_c,
           "CLAHE" if low_c else "None")
    if low_c:
        plan.append(_spec("clahe", f"Luma deviation {m['std']:.1f} is below 42, so the image looks flat."))

    # 7. saturation
    low_s = (not gray) and m["saturation"] < 50
    high_s = (not gray) and m["saturation"] > 170
    decide("Saturation", "none (grayscale)" if gray else f"{m['saturation']:.0f}/255", "outside 50-170",
           low_s or high_s, "Boost saturation" if low_s else "Reduce saturation" if high_s else "None")
    if low_s or high_s:
        plan.append(_spec("saturation", f"Mean saturation {m['saturation']:.0f}/255 is {'below 50, so colours look muted' if low_s else 'above 170, so colours look harsh'}."))

    # 8. resolution
    longest = max(width, height)
    small = ctx.allow_upscale and longest < ctx.upscale_below
    decide("Resolution", f"{width} x {height}", f"longest side below {ctx.upscale_below}" + ("" if ctx.allow_upscale else " (upscale off)"),
           small, "Upscale 2x" if small else "None")
    if small:
        plan.append(_spec("upscale", f"Longest side is {longest}px, below the {ctx.upscale_below}px threshold."))

    # 9. sharpening (last, at final resolution)
    denoised = any(s["key"] == "denoise" for s in plan)
    upscaled = small
    soft = m["sharpness"] < 70
    post_soft = (upscaled or denoised) and m["sharpness"] < 90
    need = soft or post_soft
    decide("Sharpness", f"index {m['sharpness']:.0f}/100", "below 70 (below 90 after denoise or upscale)", need,
           "Unsharp mask" if need else "None")
    if need:
        if soft:
            why = f"Sharpness index {m['sharpness']:.0f}/100 is below 70."
        else:
            why = "Denoising or upscaling softens fine detail, so a light sharpen restores it."
        plan.append(_spec("sharpen", why))

    return plan, decisions


def _spec_denoise(variant, reason):
    if variant == "nlm":
        return {"key": "denoise", "name": "Non-local means denoise", "category": "noise", "variant": "nlm",
                "library": "OpenCV (cv2.fastNlMeansDenoisingColored)",
                "algorithm": "Average pixels whose surrounding 7x7 patches look alike, searching a 21x21 window. Removes noise while keeping edges and texture.",
                "reason": reason, "effect": {"key": "noise", "label": "Noise level (sigma)", "better": "lower"}}
    return {"key": "denoise", "name": "Bilateral filter", "category": "noise", "variant": "bilateral",
            "library": "OpenCV (cv2.bilateralFilter)",
            "algorithm": "Gaussian smoothing weighted by both distance and colour difference, so flat areas smooth out while edges stay put.",
            "reason": reason, "effect": {"key": "noise", "label": "Noise level (sigma)", "better": "lower"}}
