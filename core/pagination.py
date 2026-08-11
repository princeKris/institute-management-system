"""Small pagination helper for multi-table and template-only views."""

from django.core.paginator import Paginator


def paginate_collection(request, collection, *, per_page=25, parameter="page"):
    paginator = Paginator(collection, per_page)
    page = paginator.get_page(request.GET.get(parameter))
    query = request.GET.copy()
    query.pop(parameter, None)
    query.pop("export", None)
    return page, query.urlencode()

