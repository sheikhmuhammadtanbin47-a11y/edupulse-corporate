from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path
from django.views.static import serve

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("core.urls")),
    # Serve uploaded avatar images. Fine at this scale; on Render
    # free tier the disk is ephemeral, so avatars reset on redeploy
    # (documented in README). Use object storage for production.
    re_path(r"^media/(?P<path>.*)$", serve,
            {"document_root": settings.MEDIA_ROOT}),
]
