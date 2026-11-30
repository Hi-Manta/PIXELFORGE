import json
import mimetypes
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.core.files.base import ContentFile
from django.core.paginator import Paginator
from django.db.models import Avg, Count, Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from . import runner
from .engine import imageio
from .engine.planner import INTENSITY, OP_META
from .models import EnhancementJob, PipelineStep
from .serializers import build_report, serialize_job

FORMAT_MIME = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
STALE_AFTER = timedelta(minutes=20)


def _toolbox():
    rows = [("Non-local means", "OpenCV"), ("Bilateral filter", "OpenCV"), ("Near-neutral white balance", "NumPy + OpenCV")]
    rows += [(v[0], v[2].split(" (")[0]) for k, v in OP_META.items() if k != "white_balance"]
    rows.insert(5, ("Shadow/highlight curve", "OpenCV + NumPy"))
    seen, out = set(), []
    for name, lib in rows:
        if name not in seen:
            seen.add(name)
            out.append({"name": name, "lib": lib})
    return out


def _options(request):
    intensity = request.POST.get("intensity", "balanced")
    if intensity not in INTENSITY:
        intensity = "balanced"
    return intensity, request.POST.get("upscale") == "on"


@require_GET
def index(request):
    done = EnhancementJob.objects.filter(status=EnhancementJob.DONE)
    agg = done.aggregate(n=Count("id"), t=Avg("total_ms"))
    gains = [j.quality_gain for j in done.only("quality_before", "quality_after")[:200] if j.quality_gain is not None]
    stats = {
        "count": agg["n"] or 0,
        "avg_gain": round(sum(gains) / len(gains), 1) if gains else None,
        "avg_seconds": round((agg["t"] or 0) / 1000, 2) if agg["n"] else None,
        "steps": PipelineStep.objects.filter(job__status=EnhancementJob.DONE, skipped=False).exclude(category="system").count(),
    }
    ctx = {
        "recent": EnhancementJob.objects.all()[:6],
        "stats": stats,
        "toolbox": _toolbox(),
        "max_mb": round(settings.PIXELFORGE_MAX_UPLOAD_BYTES / (1024 * 1024)),
        "max_bytes": settings.PIXELFORGE_MAX_UPLOAD_BYTES,
        "ephemeral": settings.PIXELFORGE_EPHEMERAL,
        "max_mp": settings.PIXELFORGE_MAX_PIXELS // 1_000_000,
        "nav": "studio",
    }
    return render(request, "studio/index.html", ctx)


@require_POST
def upload(request):
    wants_json = request.headers.get("X-Requested-With") == "fetch"

    def fail(msg, status=400):
        if wants_json:
            return JsonResponse({"error": msg}, status=status)
        messages.error(request, msg)
        return redirect("studio:index")

    f = request.FILES.get("image")
    if not f:
        return fail("The server did not receive an image. Choose a file and try again.")
    if f.size > settings.PIXELFORGE_MAX_UPLOAD_BYTES:
        return fail(f"File is {f.size / 1048576:.1f} MB. The limit is {settings.PIXELFORGE_MAX_UPLOAD_BYTES / 1048576:.0f} MB.", 413)
    try:
        fmt, w, h = imageio.inspect_upload(f, settings.PIXELFORGE_ALLOWED_FORMATS, settings.PIXELFORGE_MAX_PIXELS)
    except imageio.ImageRejected as exc:
        return fail(str(exc))

    intensity, upscale = _options(request)
    job = EnhancementJob(original_name=Path(f.name).name[:200] or "image", intensity=intensity,
                         allow_upscale=upscale, original_bytes=f.size, source_format=fmt, width=w, height=h)
    job.original.save(f.name, f, save=False)
    job.save()
    runner.start(job.pk)
    target = reverse("studio:job", kwargs={"pk": job.pk})
    if wants_json:
        return JsonResponse({"url": target})
    return redirect(target)


def _refresh_stale(job):
    if job.is_active and not runner.is_running(job.pk) and timezone.now() - job.created_at > timedelta(seconds=20):
        job.status = EnhancementJob.FAILED
        job.error = "The worker stopped before this image finished (server restarted). Run it again."
        job.finished_at = timezone.now()
        job.save(update_fields=["status", "error", "finished_at"])
    return job


@require_GET
def job_page(request, pk):
    job = _refresh_stale(get_object_or_404(EnhancementJob, pk=pk))
    return render(request, "studio/job.html", {"job": job, "job_data": serialize_job(job), "nav": "studio"})


@require_GET
def job_api(request, pk):
    job = _refresh_stale(get_object_or_404(EnhancementJob, pk=pk))
    resp = JsonResponse(serialize_job(job))
    resp["Cache-Control"] = "no-store"
    return resp


@require_GET
def image(request, pk, kind):
    job = get_object_or_404(EnhancementJob, pk=pk)
    if kind == "original":
        if job.source_format in FORMAT_MIME:
            resp = FileResponse(job.original.open("rb"), content_type=FORMAT_MIME[job.source_format])
        else:
            resp = HttpResponse(imageio.browser_safe_bytes(job.original.path), content_type="image/png")
    elif kind in ("enhanced", "thumb"):
        f = job.enhanced if kind == "enhanced" else job.thumbnail
        if not f:
            raise Http404("Not ready")
        resp = FileResponse(f.open("rb"), content_type="image/png" if kind == "enhanced" else "image/jpeg")
    else:
        raise Http404
    resp["Cache-Control"] = "private, max-age=3600"
    return resp


@require_GET
def download(request, pk, fmt):
    job = get_object_or_404(EnhancementJob, pk=pk)
    stem = Path(job.original_name).stem or "image"
    if fmt == "original":
        mime = mimetypes.guess_type(job.original_name)[0] or "application/octet-stream"
        resp = FileResponse(job.original.open("rb"), content_type=mime, as_attachment=True, filename=job.original_name)
        return resp
    if fmt not in ("png", "jpg", "webp") or not job.enhanced:
        raise Http404
    try:
        quality = max(40, min(100, int(request.GET.get("q", 95))))
    except ValueError:
        quality = 95
    data, mime, ext = imageio.convert_bytes(job.enhanced.path, fmt, quality)
    resp = HttpResponse(data, content_type=mime)
    resp["Content-Disposition"] = f'attachment; filename="{stem}_pixelforge.{ext}"'
    return resp


@require_GET
def report(request, pk):
    job = get_object_or_404(EnhancementJob, pk=pk)
    body = json.dumps(build_report(job), indent=2, ensure_ascii=False)
    resp = HttpResponse(body, content_type="application/json")
    resp["Content-Disposition"] = f'attachment; filename="{Path(job.original_name).stem}_pixelforge_report.json"'
    return resp


@require_POST
def reprocess(request, pk):
    src = get_object_or_404(EnhancementJob, pk=pk)
    intensity, upscale = _options(request)
    job = EnhancementJob(original_name=src.original_name, intensity=intensity, allow_upscale=upscale,
                         original_bytes=src.original_bytes, source_format=src.source_format,
                         width=src.width, height=src.height)
    with src.original.open("rb") as fh:
        job.original.save(src.original_name, ContentFile(fh.read()), save=False)
    job.save()
    runner.start(job.pk)
    return redirect("studio:job", pk=job.pk)


def _purge(job):
    for f in (job.original, job.enhanced, job.thumbnail):
        if f:
            f.delete(save=False)
    job.delete()


@require_POST
def delete(request, pk):
    job = get_object_or_404(EnhancementJob, pk=pk)
    if job.is_active and runner.is_running(job.pk):
        messages.error(request, "This image is still processing. Wait for it to finish.")
        return redirect("studio:job", pk=job.pk)
    _purge(job)
    messages.success(request, "Deleted from history.")
    return redirect("studio:history")


@require_POST
def clear_history(request):
    n = 0
    for job in EnhancementJob.objects.all():
        if job.is_active and runner.is_running(job.pk):
            continue
        _purge(job)
        n += 1
    messages.success(request, f"Removed {n} image{'s' if n != 1 else ''} from history.")
    return redirect("studio:history")


@require_GET
def history(request):
    qs = EnhancementJob.objects.all()
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    if q:
        qs = qs.filter(original_name__icontains=q)
    if status in ("done", "failed", "processing"):
        qs = qs.filter(Q(status="processing") | Q(status="queued")) if status == "processing" else qs.filter(status=status)
    page = Paginator(qs.annotate(step_count=Count("steps")).order_by("-created_at"), 12).get_page(request.GET.get("page"))
    return render(request, "studio/history.html", {
        "page": page, "q": q, "status": status, "total": EnhancementJob.objects.count(), "nav": "history",
    })
