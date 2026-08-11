from contextlib import contextmanager
from contextvars import ContextVar

from asgiref.sync import iscoroutinefunction, markcoroutinefunction


_current_actor = ContextVar("audit_current_actor", default=None)


def get_current_actor():
    """Return the authenticated actor for the current request, if any."""
    actor = _current_actor.get()
    if actor is None or not getattr(actor, "is_authenticated", False):
        return None
    return actor


@contextmanager
def audit_actor(actor):
    """Temporarily expose an actor to audit-producing services and signals."""
    authenticated_actor = (
        actor if getattr(actor, "is_authenticated", False) else None
    )
    token = _current_actor.set(authenticated_actor)
    try:
        yield authenticated_actor
    finally:
        _current_actor.reset(token)


class AuditActorMiddleware:
    """Make request.user available to audit signals for this request only.

    This middleware must run after Django's AuthenticationMiddleware.
    """

    sync_capable = True
    async_capable = True

    def __init__(self, get_response):
        self.get_response = get_response
        self.is_async = iscoroutinefunction(get_response)
        if self.is_async:
            markcoroutinefunction(self)

    def __call__(self, request):
        if self.is_async:
            return self.__acall__(request)
        with audit_actor(getattr(request, "user", None)):
            return self.get_response(request)

    async def __acall__(self, request):
        with audit_actor(getattr(request, "user", None)):
            return await self.get_response(request)
