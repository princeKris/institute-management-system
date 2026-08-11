from django import template


register = template.Library()


@register.filter
def duration_hm(value):
    if value is None:
        return "In progress"
    try:
        total_seconds = max(0, int(value.total_seconds()))
    except (AttributeError, TypeError, ValueError):
        return "—"
    hours, remainder = divmod(total_seconds, 3600)
    minutes = remainder // 60
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m"
