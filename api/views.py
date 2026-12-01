import csv
import json

from django.contrib.auth import authenticate, login, logout
from django.core.files.storage import default_storage
from django.db import transaction
from django.http import JsonResponse, StreamingHttpResponse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST
from rest_framework import viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .models import User, Enquiry, BlogOrCaseStudy, TeamMember
from .serializers import (
    UserSerializer, EnquirySerializer, BlogSerializer, TeamMemberSerializer,
)


# ---------- auth ----------
# Needed before login so the frontend can get a CSRF token
@require_GET
@ensure_csrf_cookie
def csrf_view(request):
    return JsonResponse({"detail": "CSRF cookie set"})


def _user_json(u):
    return {"id": u.id, "name": u.name, "email_id": u.email_id, "roles": u.roles}


def _unauthorized():
    return JsonResponse({"detail": "Not authenticated"}, status=401)


@require_POST
def login_view(request):
    try:
        data = json.loads(request.body)
    except ValueError:
        return JsonResponse({"detail": "Invalid JSON"}, status=400)

    if not isinstance(data, dict):
        return JsonResponse({"detail": "Expected a JSON object"}, status=400)

    email, password = data.get("email_id"), data.get("password")
    if not isinstance(email, str) or not isinstance(password, str):
        return JsonResponse({"detail": "Email and password are required"}, status=400)

    user = authenticate(request, username=email, password=password)
    if user is None:
        return JsonResponse({"detail": "Invalid credentials"}, status=400)

    login(request, user)
    return JsonResponse(_user_json(user))


@require_POST
def logout_view(request):
    if not request.user.is_authenticated:
        return _unauthorized()
    logout(request)
    return JsonResponse({"detail": "Logged out"})


@require_GET
def me_view(request):
    if not request.user.is_authenticated:
        return _unauthorized()
    return JsonResponse(_user_json(request.user))


# ---------- dashboard ----------
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def dashboard_counts(request):
    return Response({
        "users": User.objects.count(),
        "enquiries": Enquiry.objects.count(),
        "blogs": BlogOrCaseStudy.objects.filter(is_blog=True).count(),
        "case_studies": BlogOrCaseStudy.objects.filter(is_blog=False).count(),
        "team_members": TeamMember.objects.count(),
    })


# ---------- users ----------
class UserViewSet(viewsets.ModelViewSet):
    queryset = User.objects.order_by("id")
    serializer_class = UserSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]

    def check_permissions(self, request):
        super().check_permissions(request)
        owner_actions = {"retrieve", "partial_update", "destroy"}
        if self.action in owner_actions and request.user.roles != User.Role.OWNER:
            raise PermissionDenied("Only an owner can do this.")

    def perform_destroy(self, instance):
        if instance.pk == self.request.user.pk:
            raise PermissionDenied("You cannot delete your own account.")
        if instance.roles == User.Role.OWNER:
            raise PermissionDenied("Owner accounts cannot be deleted.")
        instance.delete()


# ---------- file cleanup ----------
def _file_paths(obj):
    if isinstance(obj, BlogOrCaseStudy):
        return set(obj.image or [])
    return {obj.image.name} if obj.image else set()


def _delete_after_commit(paths):
    def delete_files():
        for path in paths:
            default_storage.delete(path)
    transaction.on_commit(delete_files)


class FileCleanupMixin:
    def perform_update(self, serializer):
        old_paths = _file_paths(serializer.instance)
        obj = serializer.save()
        _delete_after_commit(old_paths - _file_paths(obj))

    def perform_destroy(self, instance):
        old_paths = _file_paths(instance)
        instance.delete()
        _delete_after_commit(old_paths)


# ---------- content ----------
def _csv_safe(value):
    text = "" if value is None else str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")) or text.startswith(("\t", "\r")):
        return "'" + text
    return text


class EnquiryViewSet(viewsets.ModelViewSet):
    queryset = Enquiry.objects.order_by("-id")
    serializer_class = EnquirySerializer
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=["get"], url_path="export")
    def export(self, request):
        class Echo:
            def write(self, value):
                return value

        writer = csv.writer(Echo())
        columns = ["id", "name", "phone_number", "email_id", "profile_link", "message"]

        def rows():
            yield writer.writerow(columns)
            for e in Enquiry.objects.order_by("id").iterator():
                yield writer.writerow([_csv_safe(getattr(e, c)) for c in columns])

        resp = StreamingHttpResponse(rows(), content_type="text/csv; charset=utf-8")
        resp["Content-Disposition"] = 'attachment; filename="enquiries.csv"'
        return resp


class BlogViewSet(FileCleanupMixin, viewsets.ModelViewSet):
    serializer_class = BlogSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        qs = BlogOrCaseStudy.objects.order_by("-id")
        is_blog = self.request.query_params.get("is_blog")
        if self.action == "list" and is_blog in ("0", "1"):
            qs = qs.filter(is_blog=is_blog == "1")
        return qs


class TeamMemberViewSet(FileCleanupMixin, viewsets.ModelViewSet):
    queryset = TeamMember.objects.order_by("id")
    serializer_class = TeamMemberSerializer
    permission_classes = [IsAuthenticated]