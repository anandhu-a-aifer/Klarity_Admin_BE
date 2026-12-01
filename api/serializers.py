import os

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.files.storage import default_storage
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.fields import empty
import re

from .models import User, Enquiry, BlogOrCaseStudy, TeamMember, upload_to


MAX_IMAGE_SIZE = 5 * 1024 * 1024
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}


def validate_upload(file):
    ext = os.path.splitext(file.name)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise serializers.ValidationError("Only JPG, PNG and WebP are allowed.")
    if file.size > MAX_IMAGE_SIZE:
        raise serializers.ValidationError("Each image must be 5 MB or smaller.")


class FormBooleanField(serializers.BooleanField):
    # A missing form value stays missing instead of becoming False
    default_empty_html = empty


class UserSerializer(serializers.ModelSerializer):
    password = serializers.CharField(
        write_only=True, required=False, trim_whitespace=False
    )

    class Meta:
        model = User
        fields = ["id", "name", "email_id", "phone_number", "password", "roles"]

    def _actor(self):
        user = self.context["request"].user
        if not user.is_authenticated:
            raise PermissionDenied("Login required.")
        return user

    def validate_roles(self, value):
        actor = self._actor()
        if self.instance and value != self.instance.roles:
            raise serializers.ValidationError("Roles cannot be changed.")
        if value == User.Role.OWNER and actor.roles != User.Role.OWNER:
            raise serializers.ValidationError("Only an owner can create an owner.")
        return value

    def validate(self, attrs):
        password = attrs.get("password")
        if self.instance is None and password is None:
            raise serializers.ValidationError({"password": "This field is required."})
        if password is not None:
            data = {k: v for k, v in attrs.items() if k != "password"}
            candidate = self.instance or User(**data)
            try:
                validate_password(password, candidate)
            except DjangoValidationError as e:
                raise serializers.ValidationError({"password": e.messages})
        return attrs

    def create(self, validated):
        self._actor()
        return User.objects.create_user(**validated)

    def update(self, instance, validated):
        if self._actor().roles != User.Role.OWNER:
            raise PermissionDenied("Only an owner can update admins.")
        if instance.roles == User.Role.OWNER:
            raise PermissionDenied("Owner accounts cannot be updated.")
        password = validated.pop("password", None)
        if password is not None:
            instance.set_password(password)
        return super().update(instance, validated)


class EnquirySerializer(serializers.ModelSerializer):
    class Meta:
        model = Enquiry
        fields = "__all__"
        def validate_phone_number(self, value):
        # remove spaces, hyphens and brackets
            cleaned = re.sub(r"[\s\-()]", "", value)

            if not re.fullmatch(r"\+?[0-9]{7,15}", cleaned):
                raise serializers.ValidationError(
                "Enter a valid phone number (7-15 digits, optional leading +)."
            )
            return cleaned


class TeamMemberSerializer(serializers.ModelSerializer):
    image = serializers.ImageField(
        required=False, allow_null=True, validators=[validate_upload]
    )

    class Meta:
        model = TeamMember
        fields = "__all__"


class BlogSerializer(serializers.ModelSerializer):
    is_blog = FormBooleanField(required=False)
    images = serializers.ListField(
        child=serializers.ImageField(validators=[validate_upload]),
        write_only=True,
        required=False,
        allow_empty=False,
    )

    class Meta:
        model = BlogOrCaseStudy
        fields = ["id", "title", "description", "image", "is_blog", "images"]
        read_only_fields = ["image"]

    def _save_files(self, files):
        return [default_storage.save(upload_to(None, f.name), f) for f in files]

    def create(self, validated):
        validated["image"] = self._save_files(validated.pop("images", []))
        return super().create(validated)

    def update(self, instance, validated):
        files = validated.pop("images", None)
        if files is not None:
            validated["image"] = self._save_files(files)
        return super().update(instance, validated)

    def to_representation(self, obj):
        data = super().to_representation(obj)
        request = self.context["request"]
        data["image"] = [
            request.build_absolute_uri(settings.MEDIA_URL + p)
            for p in (obj.image or [])
        ]
        return data