from django.urls import path

from . import views

app_name = "studio"

urlpatterns = [
    path("", views.index, name="index"),
    path("upload/", views.upload, name="upload"),
    path("history/", views.history, name="history"),
    path("history/clear/", views.clear_history, name="clear"),
    path("job/<uuid:pk>/", views.job_page, name="job"),
    path("job/<uuid:pk>/api/", views.job_api, name="api"),
    path("job/<uuid:pk>/image/<str:kind>/", views.image, name="image"),
    path("job/<uuid:pk>/download/<str:fmt>/", views.download, name="download"),
    path("job/<uuid:pk>/report.json", views.report, name="report"),
    path("job/<uuid:pk>/reprocess/", views.reprocess, name="reprocess"),
    path("job/<uuid:pk>/delete/", views.delete, name="delete"),
]
