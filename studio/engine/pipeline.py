"""Pipeline executor: runs the steps, times each one for real and records it."""
import time

import cv2

from django.conf import settings
from django.core.files.base import ContentFile
from django.utils import timezone

from ..models import EnhancementJob, PipelineStep
from . import analysis, imageio
from .ops import OPS
from .planner import INTENSITY, POST_STEPS, PRE_STEPS, build_plan

_PRE = {s["key"]: s for s in PRE_STEPS}
_POST = {s["key"]: s for s in POST_STEPS}


class Ctx:
    def __init__(self, job):
        self.intensity = job.intensity
        self.I = INTENSITY.get(job.intensity, 1.0)
        self.allow_upscale = job.allow_upscale
        self.alpha = None
        self.upscale_below = settings.PIXELFORGE_UPSCALE_BELOW
        self.nlm_max_pixels = settings.PIXELFORGE_NLM_MAX_PIXELS


def _fmt_effect(spec, before, after, bgr_before_shape=None, bgr_after_shape=None):
    eff = dict(spec["effect"])
    if eff["key"] == "resolution":
        eff["before"] = f"{bgr_before_shape[1]} x {bgr_before_shape[0]}"
        eff["after"] = f"{bgr_after_shape[1]} x {bgr_after_shape[0]}"
        eff["numeric"] = False
    else:
        eff["before"] = round(float(before[eff["key"]]), 2)
        eff["after"] = round(float(after[eff["key"]]), 2)
        eff["numeric"] = True
    return eff


def execute(job):
    ctx = Ctx(job)
    wall0 = time.perf_counter()
    order = [0]

    def record(spec, ms, params, function, reason=None, effect=None, skipped=False):
        order[0] += 1
        PipelineStep.objects.create(
            job=job, order=order[0], key=spec["key"], name=spec["name"], category=spec["category"],
            library=spec["library"], function=function, algorithm=spec["algorithm"],
            reason=reason if reason is not None else spec.get("reason", ""),
            params=params, effect=effect or {}, skipped=skipped, duration_ms=round(ms, 2),
        )

    # ---- 1. decode ----
    t = time.perf_counter()
    bgr, alpha, info = imageio.decode(job.original.path)
    ctx.alpha = alpha
    ms = (time.perf_counter() - t) * 1000
    h, w = bgr.shape[:2]
    job.width, job.height = w, h
    job.source_format = info.get("format") or ""
    job.save(update_fields=["width", "height", "source_format"])
    record(_PRE["decode"], ms, {
        "format": info.get("format"), "mode": info.get("mode"), "size": f"{w} x {h}",
        "EXIF rotation applied": info.get("exif_rotated"), "ICC profile converted to sRGB": info.get("icc_converted"),
        "alpha channel kept": info.get("has_alpha"),
    }, "Image.open(path); ImageOps.exif_transpose(im); im.convert('RGB'); cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)",
        reason="Every run starts by reading pixels into a uniform 8-bit array.")

    # ---- 2. analyse ----
    t = time.perf_counter()
    report = analysis.analyze(bgr, w, h, ctx.upscale_below)
    hist_before = analysis.histograms(bgr)
    ms = (time.perf_counter() - t) * 1000
    m = report["metrics"]
    job.analysis_before = report
    job.quality_before = report["scores"]["overall"]
    job.histograms = {"before": hist_before}
    job.save(update_fields=["analysis_before", "quality_before", "histograms"])
    record(_PRE["analyze"], ms, {
        "analysis proxy (long side)": analysis.PROXY_SIDE, "noise/blockiness crop": f"{analysis.CROP_SIDE} px centre, full resolution",
        "quality score": report["scores"]["overall"], "issues found": len(report["issues"]),
    }, "cv2.cvtColor / cv2.Laplacian / cv2.filter2D / np.bincount over the pixel array",
        reason="Planning needs measurements, not guesses.")

    # ---- 3. plan ----
    t = time.perf_counter()
    plan, decisions = build_plan(m, report["issues"], ctx, w, h)
    ms = (time.perf_counter() - t) * 1000
    job.plan = plan
    report["decisions"] = decisions
    job.analysis_before = report
    job.save(update_fields=["plan", "analysis_before"])
    record(_PRE["plan"], ms, {"rules checked": len(decisions), "algorithms selected": len(plan),
                              "intensity": f"{job.intensity} (x{ctx.I})"},
           "planner.build_plan(metrics, issues, ctx)",
           reason=("No measurement crossed a threshold. The image already meets the quality bands." if not plan
                   else f"{len(plan)} of {len(decisions)} rules triggered."))

    # ---- 4. enhancement steps (measured live) ----
    current = m
    for spec in plan:
        before_shape = bgr.shape
        t = time.perf_counter()
        out, params, func = OPS[spec["key"]](bgr, ctx, current, spec)
        ms = (time.perf_counter() - t) * 1000
        skipped_reason = params.pop("_skipped", None)
        if skipped_reason:
            record(spec, ms, {"skipped because": skipped_reason}, "not executed", skipped=True)
            continue
        after = analysis.measure(out)
        effect = _fmt_effect(spec, current, after, before_shape, out.shape)
        record(spec, ms, params, func, effect=effect)
        bgr, current = out, after

    # ---- 5. verify ----
    t = time.perf_counter()
    oh, ow = bgr.shape[:2]
    same_scale = (ow, oh) == (w, h)
    # Compare at the input scale so upscaling is not mistaken for lost sharpness.
    measured = bgr if same_scale else cv2.resize(bgr, (w, h), interpolation=cv2.INTER_AREA)
    final = analysis.analyze(measured, ow, oh, ctx.upscale_below)
    hist_after = analysis.histograms(bgr)
    ms = (time.perf_counter() - t) * 1000
    job.analysis_after = final
    job.quality_after = final["scores"]["overall"]
    job.out_width, job.out_height = ow, oh
    job.histograms = {"before": hist_before, "after": hist_after}
    job.save(update_fields=["analysis_after", "quality_after", "out_width", "out_height", "histograms"])
    record(_POST["verify"], ms, {
        "quality before": job.quality_before, "quality after": job.quality_after,
        "change": round(job.quality_after - job.quality_before, 1),
        "compared at": "input resolution" if not same_scale else "native resolution",
    }, "analysis.analyze(enhanced)", reason="The score above is measured on the output, not estimated.")

    # ---- 6. encode ----
    t = time.perf_counter()
    png = imageio.encode_png(bgr, ctx.alpha)
    thumb = imageio.encode_thumbnail(bgr, ctx.alpha)
    ms = (time.perf_counter() - t) * 1000
    job.enhanced.save("enhanced.png", ContentFile(png), save=False)
    job.thumbnail.save("thumb.jpg", ContentFile(thumb), save=False)
    record(_POST["encode"], ms, {
        "PNG size": f"{len(png) / 1024:.0f} KB", "thumbnail": "JPEG q84, 520 px",
        "metadata": "not copied", "alpha channel": ctx.alpha is not None,
    }, "Image.fromarray(rgb).save(buf, 'PNG', compress_level=4)",
        reason="PNG is lossless. JPEG and WebP downloads are made from it on request.")

    job.total_ms = round((time.perf_counter() - wall0) * 1000, 1)
    job.status = EnhancementJob.DONE
    job.finished_at = timezone.now()
    job.save()
