import tempfile
import time
from io import BytesIO

import numpy as np
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from PIL import Image

from .models import EnhancementJob


def make_png(size=(320, 240), dark=True, noise=14.0):
    rng = np.random.default_rng(3)
    y, x = np.mgrid[0:size[1], 0:size[0]]
    base = np.stack([x / size[0] * 255, y / size[1] * 255, (x + y) / sum(size) * 255], axis=-1)
    if dark:
        base *= 0.3
    base += rng.normal(0, noise, base.shape)
    buf = BytesIO()
    Image.fromarray(np.clip(base, 0, 255).astype("uint8")).save(buf, "PNG")
    return buf.getvalue()


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="pf-test-"), PIXELFORGE_SYNC=True)
class PipelineTests(TestCase):
    def setUp(self):
        self.client = Client()

    def upload(self, data=None, name="test.png", **opts):
        data = data or make_png()
        return self.client.post("/upload/", {"image": SimpleUploadedFile(name, data), **opts})

    def test_pages_load(self):
        for url in ("/", "/history/"):
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_upload_runs_pipeline_and_records_real_timings(self):
        r = self.upload(intensity="strong", upscale="on")
        self.assertEqual(r.status_code, 302)
        job = EnhancementJob.objects.get()
        self.assertEqual(job.status, "done", job.error)
        self.assertEqual((job.out_width, job.out_height), (job.width * 2, job.height * 2))
        steps = list(job.steps.all())
        keys = [s.key for s in steps]
        for key in ("decode", "analyze", "plan", "verify", "encode"):
            self.assertIn(key, keys)
        self.assertTrue(all(s.duration_ms >= 0 for s in steps))
        self.assertIn("upscale", keys)
        self.assertGreater(job.quality_after, job.quality_before)

    def test_api_downloads_and_report(self):
        self.upload()
        job = EnhancementJob.objects.get()
        data = self.client.get(f"/job/{job.pk}/api/").json()
        self.assertEqual(data["status"], "done")
        self.assertTrue(all(s["state"] in ("done", "skipped") for s in data["steps"]))
        for fmt, mime in (("png", "image/png"), ("jpg", "image/jpeg"), ("webp", "image/webp")):
            r = self.client.get(f"/job/{job.pk}/download/{fmt}/")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r["Content-Type"], mime)
        self.assertEqual(self.client.get(f"/job/{job.pk}/report.json").status_code, 200)

    def test_rejects_non_image(self):
        r = self.upload(b"nope", name="x.png")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(EnhancementJob.objects.count(), 0)

    def test_delete_removes_job(self):
        self.upload()
        job = EnhancementJob.objects.get()
        self.assertEqual(self.client.post(f"/job/{job.pk}/delete/").status_code, 302)
        self.assertEqual(EnhancementJob.objects.count(), 0)

    def test_missing_job_is_404(self):
        self.assertEqual(self.client.get("/job/00000000-0000-0000-0000-000000000000/api/").status_code, 404)


    def test_json_upload_mode(self):
        r = self.client.post("/upload/", {"image": SimpleUploadedFile("j.png", make_png())}, HTTP_X_REQUESTED_WITH="fetch")
        self.assertEqual(r.status_code, 200)
        self.assertIn("/job/", r.json()["url"])
        bad = self.client.post("/upload/", {"image": SimpleUploadedFile("j.png", b"nope")}, HTTP_X_REQUESTED_WITH="fetch")
        self.assertEqual(bad.status_code, 400)
        self.assertIn("error", bad.json())
