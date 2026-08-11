from contextvars import ContextVar

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.db.models.signals import m2m_changed, post_save, pre_save

from .middleware import get_current_actor
from .services import log_event


USER_CREATED = "USER_CREATED"
USER_SECURITY_CHANGED = "USER_SECURITY_CHANGED"
USER_GROUPS_CHANGED = "USER_GROUPS_CHANGED"
USER_PERMISSIONS_CHANGED = "USER_PERMISSIONS_CHANGED"
GROUP_PERMISSIONS_CHANGED = "GROUP_PERMISSIONS_CHANGED"

SECURITY_FIELDS = ("is_active", "is_staff", "is_superuser")
_USER_BEFORE_ATTRIBUTE = "_audit_security_before"
_M2M_BEFORE_ATTRIBUTE = "_audit_m2m_before"
_signal_logging = ContextVar("audit_security_signal_logging", default=False)


def _security_snapshot(user):
    return {
        "username": str(user.get_username()),
        **{field: bool(getattr(user, field, False)) for field in SECURITY_FIELDS},
    }


def _safe_log_event(**kwargs):
    """Prevent an audit side effect from recursively producing another event."""
    if _signal_logging.get():
        return None
    token = _signal_logging.set(True)
    try:
        return log_event(**kwargs)
    finally:
        _signal_logging.reset(token)


def _capture_user_security(sender, instance, raw=False, using=None, **kwargs):
    before = None
    if not raw and instance.pk and not instance._state.adding:
        try:
            previous = (
                sender._default_manager.using(using)
                .only("username", *SECURITY_FIELDS)
                .get(pk=instance.pk)
            )
        except sender.DoesNotExist:
            pass
        else:
            before = _security_snapshot(previous)
    setattr(instance, _USER_BEFORE_ATTRIBUTE, before)


def _audit_user_save(
    sender,
    instance,
    created=False,
    raw=False,
    using=None,
    **kwargs,
):
    before = getattr(instance, _USER_BEFORE_ATTRIBUTE, None)
    if hasattr(instance, _USER_BEFORE_ATTRIBUTE):
        delattr(instance, _USER_BEFORE_ATTRIBUTE)
    if raw:
        return

    after = _security_snapshot(instance)
    if created:
        _safe_log_event(
            action=USER_CREATED,
            obj=instance,
            user=get_current_actor(),
            description=f'Created user account "{instance.get_username()}".',
            after_data=after,
            using=using,
        )
        return
    if before is None:
        return

    changed_fields = [
        field for field in SECURITY_FIELDS if before[field] != after[field]
    ]
    if not changed_fields:
        return

    _safe_log_event(
        action=USER_SECURITY_CHANGED,
        obj=instance,
        user=get_current_actor(),
        description=(
            f'Changed security flags for user "{instance.get_username()}": '
            f'{", ".join(changed_fields)}.'
        ),
        before_data={field: before[field] for field in changed_fields},
        after_data={field: after[field] for field in changed_fields},
        using=using,
    )


def _stash_m2m_state(instance, key, value):
    states = getattr(instance, _M2M_BEFORE_ATTRIBUTE, None)
    if states is None:
        states = {}
        setattr(instance, _M2M_BEFORE_ATTRIBUTE, states)
    states[key] = value


def _pop_m2m_state(instance, key):
    states = getattr(instance, _M2M_BEFORE_ATTRIBUTE, {})
    value = states.pop(key, {})
    if not states and hasattr(instance, _M2M_BEFORE_ATTRIBUTE):
        delattr(instance, _M2M_BEFORE_ATTRIBUTE)
    return value


def _users_affected_by_user_relation(
    *, instance, reverse, pk_set, using, relation_name, clear=False
):
    user_model = get_user_model()
    if not reverse:
        return [instance]
    if clear:
        return list(
            user_model._default_manager.using(using).filter(
                **{relation_name: instance}
            )
        )
    return list(
        user_model._default_manager.using(using).filter(pk__in=pk_set or ())
    )


def _membership_ids(instance, relation_name, using):
    return sorted(
        getattr(instance, relation_name).using(using).values_list("pk", flat=True)
    )


def _permission_labels(permission_ids, using):
    permissions = (
        Permission.objects.using(using)
        .filter(pk__in=permission_ids)
        .select_related("content_type")
    )
    labels = {
        permission.pk: f"{permission.content_type.app_label}.{permission.codename}"
        for permission in permissions
    }
    return [labels[pk] for pk in permission_ids if pk in labels]


def _group_labels(group_ids, using):
    names = dict(
        Group.objects.using(using)
        .filter(pk__in=group_ids)
        .values_list("pk", "name")
    )
    return [names[pk] for pk in group_ids if pk in names]


def _describe_membership_change(label, added_labels, removed_labels):
    changes = []
    if added_labels:
        changes.append(f'added {", ".join(added_labels)}')
    if removed_labels:
        changes.append(f'removed {", ".join(removed_labels)}')
    return f"Changed {label}: {'; '.join(changes)}."


def _audit_user_membership_change(
    *,
    instance,
    action,
    reverse,
    pk_set,
    using,
    relation_name,
    reverse_filter_name,
    state_key,
    event_action,
    id_key,
    item_label,
    label_loader,
):
    if action.startswith("pre_"):
        users = _users_affected_by_user_relation(
            instance=instance,
            reverse=reverse,
            pk_set=pk_set,
            using=using,
            relation_name=reverse_filter_name,
            clear=action == "pre_clear",
        )
        _stash_m2m_state(
            instance,
            state_key,
            {
                user.pk: _membership_ids(user, relation_name, using)
                for user in users
            },
        )
        return
    if not action.startswith("post_"):
        return

    before_by_user = _pop_m2m_state(instance, state_key)
    if not before_by_user:
        return
    user_model = get_user_model()
    users = user_model._default_manager.using(using).filter(
        pk__in=before_by_user
    )
    for user in users:
        before_ids = before_by_user[user.pk]
        after_ids = _membership_ids(user, relation_name, using)
        added_ids = sorted(set(after_ids) - set(before_ids))
        removed_ids = sorted(set(before_ids) - set(after_ids))
        if not added_ids and not removed_ids:
            continue

        added_labels = label_loader(added_ids, using)
        removed_labels = label_loader(removed_ids, using)
        _safe_log_event(
            action=event_action,
            obj=user,
            user=get_current_actor(),
            description=(
                f'Changed {item_label} for user "{user.get_username()}": '
                + _describe_membership_change(
                    item_label, added_labels, removed_labels
                ).removeprefix(f"Changed {item_label}: ")
            ),
            before_data={id_key: before_ids},
            after_data={
                id_key: after_ids,
                f"added_{id_key}": added_ids,
                f"removed_{id_key}": removed_ids,
            },
            using=using,
        )


def _audit_user_groups(
    sender, instance, action, reverse, model, pk_set, using, **kwargs
):
    _audit_user_membership_change(
        instance=instance,
        action=action,
        reverse=reverse,
        pk_set=pk_set,
        using=using,
        relation_name="groups",
        reverse_filter_name="groups",
        state_key=f"user-groups-{reverse}",
        event_action=USER_GROUPS_CHANGED,
        id_key="group_ids",
        item_label="groups",
        label_loader=_group_labels,
    )


def _audit_user_permissions(
    sender, instance, action, reverse, model, pk_set, using, **kwargs
):
    _audit_user_membership_change(
        instance=instance,
        action=action,
        reverse=reverse,
        pk_set=pk_set,
        using=using,
        relation_name="user_permissions",
        reverse_filter_name="user_permissions",
        state_key=f"user-permissions-{reverse}",
        event_action=USER_PERMISSIONS_CHANGED,
        id_key="permission_ids",
        item_label="permissions",
        label_loader=_permission_labels,
    )


def _audit_group_permissions(
    sender, instance, action, reverse, model, pk_set, using, **kwargs
):
    state_key = f"group-permissions-{reverse}"
    if action.startswith("pre_"):
        if not reverse:
            groups = [instance]
        elif action == "pre_clear":
            groups = list(Group.objects.using(using).filter(permissions=instance))
        else:
            groups = list(
                Group.objects.using(using).filter(pk__in=pk_set or ())
            )
        _stash_m2m_state(
            instance,
            state_key,
            {
                group.pk: _membership_ids(group, "permissions", using)
                for group in groups
            },
        )
        return
    if not action.startswith("post_"):
        return

    before_by_group = _pop_m2m_state(instance, state_key)
    if not before_by_group:
        return
    groups = Group.objects.using(using).filter(pk__in=before_by_group)
    for group in groups:
        before_ids = before_by_group[group.pk]
        after_ids = _membership_ids(group, "permissions", using)
        added_ids = sorted(set(after_ids) - set(before_ids))
        removed_ids = sorted(set(before_ids) - set(after_ids))
        if not added_ids and not removed_ids:
            continue

        added_labels = _permission_labels(added_ids, using)
        removed_labels = _permission_labels(removed_ids, using)
        _safe_log_event(
            action=GROUP_PERMISSIONS_CHANGED,
            obj=group,
            user=get_current_actor(),
            description=(
                f'Changed permissions for group "{group.name}": '
                + _describe_membership_change(
                    "permissions", added_labels, removed_labels
                ).removeprefix("Changed permissions: ")
            ),
            before_data={"permission_ids": before_ids},
            after_data={
                "permission_ids": after_ids,
                "added_permission_ids": added_ids,
                "removed_permission_ids": removed_ids,
            },
            using=using,
        )


def register_security_audit_signals():
    """Connect auth security signals idempotently."""
    user_model = get_user_model()
    label = user_model._meta.label_lower

    pre_save.connect(
        _capture_user_security,
        sender=user_model,
        dispatch_uid=f"audit.security.{label}.pre_save",
        weak=False,
    )
    post_save.connect(
        _audit_user_save,
        sender=user_model,
        dispatch_uid=f"audit.security.{label}.post_save",
        weak=False,
    )
    m2m_changed.connect(
        _audit_user_groups,
        sender=user_model.groups.through,
        dispatch_uid=f"audit.security.{label}.groups",
        weak=False,
    )
    m2m_changed.connect(
        _audit_user_permissions,
        sender=user_model.user_permissions.through,
        dispatch_uid=f"audit.security.{label}.user_permissions",
        weak=False,
    )
    m2m_changed.connect(
        _audit_group_permissions,
        sender=Group.permissions.through,
        dispatch_uid="audit.security.auth.group.permissions",
        weak=False,
    )
