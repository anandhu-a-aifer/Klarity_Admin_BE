"""
Helpers for the rich blog editor.  Place in the `api` app next to views.py.

    pip install nh3 Pillow

views.py  : from .content_rich import sanitize_html
urls.py   : from api.content_rich import ContentImageUploadView, ContentAudioUploadView
            path("content/upload-image/", ContentImageUploadView.as_view()),   # both above the router include
            path("content/upload-audio/", ContentAudioUploadView.as_view()),
"""
import os
import re
import uuid

import nh3
from django.conf import settings
from django.core.files.storage import default_storage
from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

# --------------------------------------------------------------------------
# 1. HTML sanitising (the description is stored as HTML, so clean it on save)
# --------------------------------------------------------------------------
ALLOWED_TAGS = {
    "p", "br", "h1", "h2", "h3", "h4", "strong", "b", "em", "i", "u", "s", "strike",
    "sub", "sup", "code", "pre", "blockquote", "ul", "ol", "li", "a", "img", "hr",
    "span", "mark", "table", "thead", "tbody", "tfoot", "tr", "th", "td", "colgroup", "col",
    "div", "iframe", "audio",
}
_TEXT_STYLE = {"style"}
ALLOWED_ATTRS = {
    "a": {"href", "target"},
    "img": {"src", "alt", "title", "width", "style", "data-align", "data-aspect", "data-fit"},
    "div": {"data-youtube-video", "data-page-bg"},
    "iframe": {"src", "width", "height", "allowfullscreen", "style", "data-align", "data-box-width"},
    "audio": {"src", "controls", "preload", "style", "data-align", "data-box-width"},
    "p": _TEXT_STYLE, "h1": _TEXT_STYLE, "h2": _TEXT_STYLE, "h3": _TEXT_STYLE, "h4": _TEXT_STYLE,
    "span": _TEXT_STYLE,
    "mark": {"style", "data-color"},
    "table": _TEXT_STYLE,
    "col": _TEXT_STYLE,
    "th": {"style", "colspan", "rowspan", "data-colwidth"},
    "td": {"style", "colspan", "rowspan", "data-colwidth"},
}

_COLOR = (
    r"(#[0-9a-fA-F]{3,8}"
    r"|rgba?\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}\s*(,\s*[\d.]+\s*)?\)"
    r"|[a-zA-Z]{3,20})"
)
_SIZE = r"\d{1,4}(\.\d+)?(px|em|rem|%|pt)"
_STYLE_RULES = {
    "color": _COLOR,
    "background-color": _COLOR,
    "text-align": r"(left|right|center|justify)",
    "font-size": _SIZE,
    "font-family": r"[\w\s,'\"-]{1,120}",
    "width": _SIZE,
    "min-width": _SIZE,
    "aspect-ratio": r"\d{1,2}(\.\d{1,4})?( / \d{1,2}(\.\d{1,4})?)?",
    "object-fit": r"(cover|contain|fill)",
}


def _clean_style(value):
    kept = []
    for decl in value.split(";"):
        if ":" not in decl:
            continue
        prop, val = decl.split(":", 1)
        prop, val = prop.strip().lower(), val.strip()
        rule = _STYLE_RULES.get(prop)
        if rule and re.fullmatch(rule, val):
            kept.append(f"{prop}: {val}")
    return "; ".join(kept) or None


_YT_EMBED = re.compile(r"https://www\.youtube(-nocookie)?\.com/embed/[\w-]{6,20}(\?[\w=&%.-]{0,200})?")
_AUDIO_SRC = re.compile(r"/?[\w:/.\-]*content/audio/[0-9a-f]{32}\.(mp3|wav|ogg|m4a|aac)")
_ALIGNS = {"left", "center", "right", "float-left", "float-right"}


def _attr_filter(tag, attr, value):
    if attr == "style":
        return _clean_style(value)
    if attr == "width":  # img / iframe width, e.g. "60%" or "480"
        return value if re.fullmatch(r"\d{1,4}%?", value) else None
    if attr == "height":
        return value if re.fullmatch(r"\d{1,4}", value) else None
    if attr == "data-align":
        return value if value in _ALIGNS else None
    if attr == "data-box-width":
        return value if re.fullmatch(r"\d{1,3}%", value) else None
    if attr == "data-aspect":
        return value if re.fullmatch(r"\d{1,2}(\.\d{1,4})?", value) else None
    if attr == "data-fit":
        return value if value in {"cover", "contain", "fill"} else None
    if attr == "data-youtube-video":
        return ""
    if attr == "data-page-bg":
        return value if re.fullmatch(r"#[0-9a-fA-F]{6}", value) else None
    if attr == "preload":
        return value if value in {"none", "metadata"} else None
    if attr == "controls":
        return ""
    if attr == "allowfullscreen":
        return "true"
    if attr == "src" and tag == "iframe":  # only YouTube players may be embedded
        return value if _YT_EMBED.fullmatch(value) else None
    if attr == "src" and tag == "audio":  # only audio uploaded through this app
        return value if _AUDIO_SRC.fullmatch(value) and value.startswith(("/", settings.MEDIA_URL, "http")) else None
    if attr in {"colspan", "rowspan"}:
        return value if re.fullmatch(r"\d{1,2}", value) else None
    if attr == "data-colwidth":
        return value if re.fullmatch(r"[\d,]{1,40}", value) else None
    if attr == "data-color":
        return value if re.fullmatch(_COLOR, value) else None
    if attr == "target":
        return "_blank" if value == "_blank" else None
    return value


def sanitize_html(html: str) -> str:
    return nh3.clean(
        html or "",
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRS,
        attribute_filter=_attr_filter,
        url_schemes={"http", "https", "mailto"},
        link_rel="noopener noreferrer",
    )


# --------------------------------------------------------------------------
# 2. Image saving for in-body images
# --------------------------------------------------------------------------
ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
MAX_BYTES = 5 * 1024 * 1024  # 5 MB


def save_image(f, subdir="content/body"):
    """Validate an uploaded image and return its RELATIVE storage path."""
    from PIL import Image

    ext = os.path.splitext(f.name)[1].lower()
    if ext not in ALLOWED_EXT:
        raise ValueError("Only JPG, PNG, WEBP or GIF images are allowed.")
    if f.size > MAX_BYTES:
        raise ValueError("Each image must be 5 MB or smaller.")
    try:
        f.seek(0)
        Image.open(f).verify()
        f.seek(0)
    except Exception:
        raise ValueError("That file is not a valid image.")
    return default_storage.save(f"{subdir}/{uuid.uuid4().hex}{ext}", f)


def public_url(request, rel_path):
    return request.build_absolute_uri(settings.MEDIA_URL + rel_path)


# --------------------------------------------------------------------------
# 3. POST /api/admin/content/upload-image/   (images inside the blog body)
# --------------------------------------------------------------------------
class ContentImageUploadView(APIView):
    authentication_classes = [SessionAuthentication]  # enforces CSRF
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        f = request.FILES.get("image")
        if not f:
            return Response({"detail": "No image provided."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            rel = save_image(f)
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"url": public_url(request, rel)}, status=status.HTTP_201_CREATED)


# --------------------------------------------------------------------------
# 4. Audio saving + POST /api/admin/content/upload-audio/
# --------------------------------------------------------------------------
AUDIO_EXT = {".mp3", ".wav", ".ogg", ".m4a", ".aac"}
AUDIO_MAX_BYTES = 25 * 1024 * 1024  # 25 MB


def _looks_like_audio(head: bytes) -> bool:
    return (
        head[:3] == b"ID3"                                  # mp3 with tag
        or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0)  # mp3 / aac frame
        or (head[:4] == b"RIFF" and head[8:12] == b"WAVE")  # wav
        or head[:4] == b"OggS"                              # ogg
        or head[4:8] == b"ftyp"                             # m4a
    )


def save_audio(f, subdir="content/audio"):
    """Validate an uploaded audio file and return its RELATIVE storage path."""
    ext = os.path.splitext(f.name)[1].lower()
    if ext not in AUDIO_EXT:
        raise ValueError("Only MP3, WAV, OGG, M4A or AAC audio is allowed.")
    if f.size > AUDIO_MAX_BYTES:
        raise ValueError("Audio must be 25 MB or smaller.")
    f.seek(0)
    head = f.read(12)
    f.seek(0)
    if not _looks_like_audio(head):
        raise ValueError("That file is not a valid audio file.")
    return default_storage.save(f"{subdir}/{uuid.uuid4().hex}{ext}", f)


class ContentAudioUploadView(APIView):
    authentication_classes = [SessionAuthentication]  # enforces CSRF
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        f = request.FILES.get("audio")
        if not f:
            return Response({"detail": "No audio provided."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            rel = save_audio(f)
        except ValueError as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"url": public_url(request, rel)}, status=status.HTTP_201_CREATED)