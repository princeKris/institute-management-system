import mimetypes
from pathlib import Path, PurePosixPath

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404

from staff.access import get_staff_branch_scope
from staff.models import Staff
from students.access import scope_student_queryset
from students.models import Student


def _authorized_photo(user, relative_path):
    if relative_path.startswith("students/photos/"):
        if not user.has_perm("students.view_student"):
            return False
        return scope_student_queryset(
            Student.objects.filter(photo=relative_path),
            user,
        ).exists()

    if relative_path.startswith("staff/photos/"):
        if not user.has_perm("staff.view_staff"):
            return False
        queryset = get_staff_branch_scope(user).apply_to_staff(
            Staff.objects.filter(photo=relative_path)
        )
        return queryset.exists()

    return False


@login_required
def protected_media(request, path):
    """Serve milestone-one profile photos only after permission and branch checks."""
    relative_path = PurePosixPath(path).as_posix().lstrip("/")
    if not _authorized_photo(request.user, relative_path):
        raise Http404

    media_root = Path(settings.MEDIA_ROOT).resolve()
    requested_file = (media_root / Path(relative_path)).resolve()
    if not requested_file.is_relative_to(media_root) or not requested_file.is_file():
        raise Http404

    content_type, _ = mimetypes.guess_type(requested_file.name)
    response = FileResponse(
        requested_file.open("rb"),
        content_type=content_type or "application/octet-stream",
    )
    response["Cache-Control"] = "private, max-age=300"
    response["X-Content-Type-Options"] = "nosniff"
    return response
