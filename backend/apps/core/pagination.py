from rest_framework.pagination import PageNumberPagination


class StandardPagination(PageNumberPagination):
    """`?page=2&page_size=50`, capped so a client cannot request an unbounded page."""

    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 200
