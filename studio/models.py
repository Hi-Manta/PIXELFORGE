import uuid
from pathlib import Path

from django.db import models
from django.utils import timezone


def original_path(instance, filename):
    ext = Path(filename).suffix.lower() or ".img"
    return f"originals/{instance.id}{ext}"


def enhanced_path(instance, filename):
    return f"enhanced/{instance.id}.png"


def thumb_path(instance, filename):
    return f"thumbs/{instance.id}.jpg"


class EnhancementJob(models.Model):
    QUEUED, PROCESSING, DONE, FAILED = "queued", "processing", "done", "failed"
    STATUS_CHOICES = [(s, s) for s in (QUEUED, PROCESSING, DONE, FAILED)]

    INTENSITY_CHOICES = [("subtle", "Subtle"), ("balanced", "Balanced"), ("strong", "Strong")]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    original_name = models.CharField(max_length=255)
    original = models.FileField(upload_to=original_path)
    enhanced = models.FileField(upload_to=enhanced_path, blank=True)
    thumbnail = models.FileField(upload_to=thumb_path, blank=True)

    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=QUEUED, db_index=True)
    error = models.TextField(blank=True)

    intensity = models.CharField(max_length=10, choices=INTENSITY_CHOICES, default="balanced")
    allow_upscale = models.BooleanField(default=True)

    source_format = models.CharField(max_length=10, blank=True)
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    out_width = models.PositiveIntegerField(default=0)
    out_height = models.PositiveIntegerField(default=0)
    original_bytes = models.PositiveBigIntegerField(default=0)

    quality_before = models.FloatField(null=True, blank=True)
    quality_after = models.FloatField(null=True, blank=True)
    analysis_before = models.JSONField(default=dict, blank=True)
    analysis_after = models.JSONField(default=dict, blank=True)
    plan = models.JSONField(default=list, blank=True)
    histograms = models.JSONField(default=dict, blank=True)

    total_ms = models.FloatField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.original_name} [{self.status}]"

    @property
    def quality_gain(self):
        if self.quality_before is None or self.quality_after is None:
            return None
        return round(self.quality_after - self.quality_before, 1)

    @property
    def is_active(self):
        return self.status in (self.QUEUED, self.PROCESSING)


class PipelineStep(models.Model):
    job = models.ForeignKey(EnhancementJob, related_name="steps", on_delete=models.CASCADE)
    order = models.PositiveIntegerField()
    key = models.CharField(max_length=40)
    name = models.CharField(max_length=120)
    category = models.CharField(max_length=40)
    library = models.CharField(max_length=160)
    function = models.CharField(max_length=400)
    algorithm = models.TextField()
    reason = models.TextField(blank=True)
    params = models.JSONField(default=dict, blank=True)
    effect = models.JSONField(default=dict, blank=True)
    skipped = models.BooleanField(default=False)
    duration_ms = models.FloatField(default=0.0)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["order"]
