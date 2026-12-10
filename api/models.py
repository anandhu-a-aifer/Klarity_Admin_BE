


import os, uuid
from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models



# Create your models here.

def upload_to(instance, filename):
    ext = os.path.splitext(filename)[1].lower()
    return f"uploads/{uuid.uuid4().hex}{ext}"          # randomized, non-colliding

class UserManager(BaseUserManager):
    def create_user(self, email_id, password=None, **extra):
        if not email_id:
            raise ValueError("Email is required")
        user = self.model(email_id=self.normalize_email(email_id), **extra)
        user.set_password(password)  # stores a hash, never plain text
        user.save(using=self._db)
        return user

    def create_superuser(self, email_id, password=None, **extra):
        extra["roles"] = self.model.Role.OWNER
        return self.create_user(email_id, password, **extra)


class User(AbstractBaseUser):
    name = models.CharField(max_length=150)
    email_id = models.EmailField(max_length=254, unique=True)
    phone_number = models.CharField(max_length=20)
    last_login = None                                   # your table has no last_login column

    USERNAME_FIELD = "email_id"
    REQUIRED_FIELDS = ["name", "phone_number"]
    objects = UserManager()

    class Role(models.TextChoices):
        ADMIN = "admin", "Admin"
        OWNER = "owner", "Owner"

    # keep your existing fields

    roles = models.CharField(
        max_length=10,
        choices=Role.choices,
        default=Role.ADMIN,
    )

    class Meta:
        db_table = "users"
        managed = False


class Enquiry(models.Model):
    name = models.CharField(max_length=150)
    phone_number = models.CharField(max_length=20)
    email_id = models.EmailField(max_length=254)
    profile_link = models.URLField(max_length=500, null=True, blank=True)
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "enquiries"
        managed = False


class BlogOrCaseStudy(models.Model):
    title = models.CharField(max_length=255)
    description = models.TextField()
    image = models.JSONField()                          # list of relative image paths
    is_blog = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "blogs_or_case_studies"
        managed = False


class TeamMember(models.Model):
    name = models.CharField(max_length=150)
    designation = models.CharField(max_length=150)
    image = models.ImageField(upload_to=upload_to, max_length=500, null=True, blank=True)
    short_biography = models.TextField()
    phone_number = models.CharField(max_length=20)
    email_id = models.EmailField(max_length=254)
    profile = models.URLField(max_length=500, null=True, blank=True)

    class Meta:
        db_table = "team_members"
        managed = False