import os
from urllib.parse import unquote, urlsplit

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.files.storage import default_storage
from django.db import transaction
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


class PhoneValidationMixin:
    def validate_phone_number(self, value):
        # remove spaces, hyphens and brackets
        cleaned = re.sub(r"[\s\-()]", "", value)

        if not re.fullmatch(r"\+?[0-9]{7,15}", cleaned):
            raise serializers.ValidationError(
                "Enter a valid phone number (7-15 digits, optional leading +)."
            )
        return cleaned


class FormBooleanField(serializers.BooleanField):
    # A missing form value stays missing instead of becoming False
    default_empty_html = empty


class UserSerializer(PhoneValidationMixin, serializers.ModelSerializer):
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
        if value not in (User.Role.OWNER, User.Role.ADMIN):
            raise serializers.ValidationError("Invalid role.")
        if self.instance:
            # Editing: only an owner can change a role, and never their own
            if value != self.instance.roles:
                if actor.roles != User.Role.OWNER:
                    raise serializers.ValidationError("Only an owner can change roles.")
                if self.instance.pk == actor.pk:
                    raise serializers.ValidationError("You can't change your own role.")
        elif value == User.Role.OWNER and actor.roles != User.Role.OWNER:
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
        actor = self._actor()
        is_owner = actor.roles == User.Role.OWNER
        is_self = instance.pk == actor.pk

        # Admins can edit themselves and other admins, never owners
        if not is_owner and not is_self and instance.roles != User.Role.ADMIN:
            raise PermissionDenied("Admins can't edit owners.")

        # Admins can't change any email or password; nobody can change their own
        email = validated.get("email_id", instance.email_id)
        if email != instance.email_id and (is_self or not is_owner):
            raise serializers.ValidationError(
                {"email_id": ["You can't change this user's email."]}
            )
        if "password" in validated and (is_self or not is_owner):
            raise serializers.ValidationError(
                {"password": ["You can't change this user's password."]}
            )

        password = validated.pop("password", None)
        if password is not None:
            instance.set_password(password)
        return super().update(instance, validated)


class EnquirySerializer(PhoneValidationMixin, serializers.ModelSerializer):
    class Meta:
        model = Enquiry
        fields = "__all__"
        read_only_fields = ["created_at"]



class TeamMemberSerializer(PhoneValidationMixin, serializers.ModelSerializer):
    image = serializers.ImageField(
        required=False, allow_null=True, validators=[validate_upload]
    )

    class Meta:
        model = TeamMember
        fields = "__all__"

    def validate_profile(self, value):
        if not value:
            return None  # store NULL, not an empty string
        if not value.lower().startswith(("http://", "https://")):
            raise serializers.ValidationError("Enter a link starting with http:// or https://")
        return value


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
        fields = ["id", "title", "description", "image", "is_blog", "images","created_at"]
        read_only_fields = ["image","created_at"]

    def _save_files(self, files):
        return [default_storage.save(upload_to(None, f.name), f) for f in files]

    def create(self, validated):
        validated["image"] = self._save_files(validated.pop("images", []))
        return super().create(validated)

    def update(self, instance, validated):
        new_files = validated.pop("images", [])
        data = self.context["request"].data
        urls = data.getlist("remove_images") if hasattr(data, "getlist") else []
        remove = {unquote(urlsplit(u).path) for u in urls}

        with transaction.atomic():
            # Lock the row so two edits can't overwrite each other's image list
            instance = type(instance).objects.select_for_update().get(pk=instance.pk)

            kept, dropped = [], []
            for path in instance.image or []:
                if self._url_path(path) in remove:
                    dropped.append(path)
                else:
                    kept.append(path)

            # if not kept and not new_files:
            #     raise serializers.ValidationError(
            #         {"images": ["Keep or add at least one image."]}
            #     )

            validated["image"] = kept + self._save_files(new_files)
            instance = super().update(instance, validated)

            # Delete files only after the database update succeeds
            for path in dropped:
                transaction.on_commit(lambda p=path: default_storage.delete(p))

        return instance

    def _image_url(self, path):
        return self.context["request"].build_absolute_uri(settings.MEDIA_URL + path)

    def _url_path(self, path):
        return unquote(urlsplit(self._image_url(path)).path)

    def to_representation(self, obj):
        data = super().to_representation(obj)
        data["image"] = [self._image_url(p) for p in (obj.image or [])]
        return data