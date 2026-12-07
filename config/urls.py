"""URL configuration for config project."""
from django.conf import settings
from django.conf.urls.static import static
from django.urls import include, path
from rest_framework.routers import SimpleRouter

from api import views
from api.password_reset import ForgotPasswordView, ResetPasswordView
from api.content_rich import ContentImageUploadView


router = SimpleRouter()
router.register("users", views.UserViewSet, basename="user")
router.register("enquiries", views.EnquiryViewSet, basename="enquiry")
router.register("content", views.BlogViewSet, basename="content")
router.register("team-members", views.TeamMemberViewSet, basename="team-member")

admin_patterns = [
    path("auth/csrf/", views.csrf_view),
    path("auth/login/", views.login_view),
    path("auth/session/", views.me_view),
    path("auth/logout/", views.logout_view),
    path("auth/forgot-password/", ForgotPasswordView.as_view()),
    path("auth/reset-password/", ResetPasswordView.as_view()),
    path("dashboard-counts/", views.dashboard_counts),
    path("content/upload-image/", ContentImageUploadView.as_view()), 
    path("", include(router.urls)),
]

urlpatterns = [
    path("api/admin/", include(admin_patterns)),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)