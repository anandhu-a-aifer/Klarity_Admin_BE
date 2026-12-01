"""
Forgot / reset password for Klarity Engine admins and owner.

No new table or column: the token is signed with SECRET_KEY, expires,
and stops working once the password changes. Works with managed = False.
"""
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import validate_password
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.utils.crypto import constant_time_compare, salted_hmac
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView

from .models import User  # change if your model has another name

SALT = "klarity.password-reset"
INVALID_LINK = "This reset link is invalid or has expired."


def _fingerprint(user):
    # Changes whenever the stored password hash changes.
    return salted_hmac(SALT, user.password, algorithm="sha256").hexdigest()


def _make_token(user):
    return signing.dumps({"id": user.pk, "fp": _fingerprint(user)}, salt=SALT)


class ForgotThrottle(AnonRateThrottle):
    scope = "forgot_password"
    rate = "5/hour"


class ResetThrottle(AnonRateThrottle):
    scope = "reset_password"
    rate = "10/hour"


class ForgotPasswordView(APIView):
    # Public: the user is not logged in, and no session cookie is used.
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ForgotThrottle]

    def post(self, request):
        email = str(request.data.get("email_id", "")).strip()
        if not email:
            return Response({"detail": "Email is required."}, status=400)

        # email_id is not unique in the schema, so handle every match.
        for user in User.objects.filter(email_id__iexact=email):
            query = urlencode({"token": _make_token(user)})
            link = f"{settings.FRONTEND_URL}/admin/reset-password?{query}"
            send_mail(
                subject="Reset your Klarity Engine password",
                message=(
                    f"Hi {user.name},\n\n"
                    f"Use this link to set a new password:\n{link}\n\n"
                    "The link expires in 30 minutes. If you did not ask for "
                    "this, ignore this email."
                ),
                from_email=settings.DEFAULT_FROM_EMAIL,
                recipient_list=[user.email_id],
                fail_silently=True,  # same reply even if sending fails
            )

        # Same message whether or not the account exists.
        return Response(
            {"detail": "If that email is registered, a reset link has been sent."}
        )


class ResetPasswordView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ResetThrottle]

    def post(self, request):
        token = str(request.data.get("token", ""))
        password = str(request.data.get("password", ""))

        try:
            data = signing.loads(
                token,
                salt=SALT,
                max_age=settings.PASSWORD_RESET_TOKEN_MAX_AGE,
            )
        except signing.BadSignature:  # also covers expired tokens
            return Response({"detail": INVALID_LINK}, status=400)

        with transaction.atomic():
            # Row lock so one link cannot be used twice at the same moment.
            user = User.objects.select_for_update().filter(pk=data["id"]).first()
            if not user or not constant_time_compare(data["fp"], _fingerprint(user)):
                return Response({"detail": INVALID_LINK}, status=400)

            try:
                validate_password(password, user)
            except ValidationError as exc:
                return Response({"detail": " ".join(exc.messages)}, status=400)

            user.password = make_password(password)
            user.save(update_fields=["password"])

        return Response({"detail": "Password updated. You can now log in."})