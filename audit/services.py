import math
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import PurePath
from uuid import UUID

from django.core.files import File
from django.db import models, router, transaction
from django.utils.functional import Promise

from .models import AuditLog


SECRET_FIELD_NAMES = frozenset(
    {
        "api_key",
        "auth_token",
        "client_secret",
        "credential",
        "credentials",
        "csrf_token",
        "password",
        "password_hash",
        "pin",
        "private_key",
        "refresh_token",
        "secret",
        "session_key",
        "token",
    }
)
SECRET_FIELD_FRAGMENTS = (
    "api_key",
    "password",
    "secret",
    "private_key",
    "access_token",
    "refresh_token",
    "session_key",
    "token",
)


def _is_secret_name(name):
    normalized = str(name).strip().lower().replace("-", "_")
    return normalized in SECRET_FIELD_NAMES or any(
        fragment in normalized for fragment in SECRET_FIELD_FRAGMENTS
    )


def _json_safe(value):
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (UUID, PurePath, Promise)):
        return str(value)
    if isinstance(value, File):
        return str(getattr(value, "name", ""))
    if isinstance(value, models.Model):
        return str(value.pk) if value.pk is not None else None
    if isinstance(value, dict):
        return {
            str(key): _json_safe(item)
            for key, item in value.items()
            if not _is_secret_name(key)
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_safe(item) for item in value]
    if isinstance(value, bytes):
        return "<binary omitted>"
    return str(value)


def model_snapshot(instance, *, exclude=None):
    """Return a JSON-safe snapshot of loaded concrete model fields.

    Foreign keys are represented by their stored identifiers, deferred fields
    are omitted rather than fetched, and common credential/secret field names
    are excluded automatically.
    """

    if not isinstance(instance, models.Model):
        raise TypeError("model_snapshot() requires a Django model instance.")

    excluded = {str(name) for name in (exclude or ())}
    deferred = instance.get_deferred_fields()
    snapshot = {}
    for field in instance._meta.concrete_fields:
        if (
            field.name in excluded
            or field.attname in excluded
            or field.name in deferred
            or field.attname in deferred
            or _is_secret_name(field.name)
            or _is_secret_name(field.attname)
        ):
            continue

        if field.is_relation and (field.many_to_one or field.one_to_one):
            value = getattr(instance, field.attname)
        else:
            value = field.value_from_object(instance)
        snapshot[field.name] = _json_safe(value)
    return snapshot


def log_event(
    *,
    action,
    obj=None,
    object_type=None,
    object_id=None,
    user=None,
    description="",
    before_data=None,
    after_data=None,
    using=None,
):
    """Append one audit event and return the immutable AuditLog instance."""

    action = str(action or "").strip().upper()
    if not action:
        raise ValueError("An audit action is required.")
    if len(action) > AuditLog._meta.get_field("action").max_length:
        raise ValueError("Audit action is too long.")

    if obj is not None:
        if not isinstance(obj, models.Model):
            raise TypeError("obj must be a Django model instance.")
        object_type = object_type or obj._meta.label
        if object_id is None:
            object_id = obj.pk

    object_type = str(object_type or "").strip()
    if not object_type:
        raise ValueError("An audit object_type is required.")
    if object_id is None or str(object_id).strip() == "":
        raise ValueError("An audit object_id is required.")
    object_id = str(object_id).strip()
    if len(object_type) > AuditLog._meta.get_field("object_type").max_length:
        raise ValueError("Audit object_type is too long.")
    if len(object_id) > AuditLog._meta.get_field("object_id").max_length:
        raise ValueError("Audit object_id is too long.")

    if user is not None and not getattr(user, "is_authenticated", False):
        user = None

    before_source = {} if before_data is None else before_data
    after_source = {} if after_data is None else after_data
    before_payload = (
        model_snapshot(before_source)
        if isinstance(before_source, models.Model)
        else _json_safe(before_source)
    )
    after_payload = (
        model_snapshot(after_source)
        if isinstance(after_source, models.Model)
        else _json_safe(after_source)
    )
    if not isinstance(before_payload, dict) or not isinstance(after_payload, dict):
        raise TypeError("before_data and after_data must be mappings or model instances.")

    database = using or router.db_for_write(AuditLog)
    with transaction.atomic(using=database):
        return AuditLog.objects.db_manager(database).create(
            user=user,
            action=action,
            object_type=object_type,
            object_id=object_id,
            description=str(description or "").strip(),
            before_data=before_payload,
            after_data=after_payload,
        )
