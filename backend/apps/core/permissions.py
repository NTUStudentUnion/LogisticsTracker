from rest_framework.permissions import BasePermission


class RolePermission(BasePermission):
    """Enforces role permissions declared on the view.

    Views declare `permission_map`, a dict from action name (ViewSet action, or lower-case HTTP
    method for plain APIViews) to either one permission code or a tuple of codes (any-of). An
    empty tuple means "any signed-in user". An action missing from the map is DENIED, so a new
    endpoint can never be exposed by forgetting to declare it.
    """

    message = "You do not have permission to do that."

    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated or not user.is_active:
            return False
        action = getattr(view, "action", None) or request.method.lower()
        required = getattr(view, "permission_map", {}).get(action)
        if required is None:
            return False
        codes = (required,) if isinstance(required, str) else tuple(required)
        if not codes:
            return True
        return user.has_any_permission(*codes)
