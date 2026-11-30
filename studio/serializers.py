"""Turn jobs into plain dicts for the JSON API, the report download and templates."""
from django.urls import reverse

from .engine import versions
from .engine.analysis import LABELS
from .engine.planner import POST_STEPS, PRE_STEPS
from .models import EnhancementJob


def _val(v):
    if isinstance(v, bool):
        return "yes" if v else "no"
    if v is None:
        return "-"
    return str(v)


def step_views(job):
    done = {s.key: s for s in job.steps.all()}
    specs = list(PRE_STEPS)
    plan_done = "plan" in done
    if job.plan:
        specs += list(job.plan)
    elif not plan_done:
        specs.append({"key": "adaptive", "name": "Enhancement algorithms", "category": "pending",
                      "library": "Chosen after analysis", "algorithm": "The planner picks classical algorithms from the measurements.",
                      "reason": ""})
    specs += list(POST_STEPS)

    out, found_active = [], False
    for spec in specs:
        row = {"key": spec["key"], "name": spec["name"], "category": spec["category"],
               "library": spec["library"], "algorithm": spec["algorithm"], "reason": spec.get("reason", "")}
        s = done.get(spec["key"])
        if s:
            row.update(state="skipped" if s.skipped else "done", function=s.function,
                       reason=s.reason, algorithm=s.algorithm, library=s.library,
                       params=[[k, _val(v)] for k, v in s.params.items()],
                       effect=s.effect or None, duration_ms=s.duration_ms)
        else:
            if not found_active and job.status in (EnhancementJob.QUEUED, EnhancementJob.PROCESSING):
                row["state"] = "running" if job.status == EnhancementJob.PROCESSING else "queued"
                found_active = True
            elif not found_active and job.status == EnhancementJob.FAILED:
                row["state"] = "failed"
                found_active = True
            else:
                row["state"] = "queued"
            row.update(function="", params=[], effect=None, duration_ms=None)
        out.append(row)
    return out


def serialize_job(job):
    steps = step_views(job)
    algo_ms = round(sum(s["duration_ms"] or 0 for s in steps), 1)
    kw = {"pk": job.pk}
    data = {
        "id": str(job.pk),
        "name": job.original_name,
        "status": job.status,
        "error": job.error,
        "intensity": job.intensity,
        "allow_upscale": job.allow_upscale,
        "source_format": job.source_format,
        "width": job.width, "height": job.height,
        "out_width": job.out_width, "out_height": job.out_height,
        "original_bytes": job.original_bytes,
        "quality_before": job.quality_before, "quality_after": job.quality_after,
        "quality_gain": job.quality_gain,
        "total_ms": job.total_ms, "algo_ms": algo_ms,
        "created_at": job.created_at.isoformat(),
        "analysis_before": job.analysis_before or None,
        "analysis_after": job.analysis_after or None,
        "histograms": job.histograms or None,
        "steps": steps,
        "labels": LABELS,
        "urls": {
            "original": reverse("studio:image", kwargs={**kw, "kind": "original"}),
            "enhanced": reverse("studio:image", kwargs={**kw, "kind": "enhanced"}),
            "png": reverse("studio:download", kwargs={**kw, "fmt": "png"}),
            "jpg": reverse("studio:download", kwargs={**kw, "fmt": "jpg"}),
            "webp": reverse("studio:download", kwargs={**kw, "fmt": "webp"}),
            "original_file": reverse("studio:download", kwargs={**kw, "fmt": "original"}),
            "report": reverse("studio:report", kwargs=kw),
            "api": reverse("studio:api", kwargs=kw),
        },
    }
    return data


def build_report(job):
    data = serialize_job(job)
    return {
        "generator": "PIXELFORGE (classical image processing, no AI/ML)",
        "engine_versions": versions(),
        "file": {"name": data["name"], "source_format": data["source_format"],
                 "input_size": f"{data['width']} x {data['height']}", "output_size": f"{data['out_width']} x {data['out_height']}"},
        "settings": {"intensity": data["intensity"], "allow_upscale": data["allow_upscale"]},
        "timing_ms": {"algorithms_total": data["algo_ms"], "wall_clock_total": data["total_ms"]},
        "quality": {"before": data["quality_before"], "after": data["quality_after"], "change": data["quality_gain"]},
        "analysis_before": data["analysis_before"],
        "analysis_after": data["analysis_after"],
        "pipeline": [
            {k: s[k] for k in ("key", "name", "category", "state", "library", "function", "algorithm", "reason", "params", "effect", "duration_ms")}
            for s in data["steps"]
        ],
    }
