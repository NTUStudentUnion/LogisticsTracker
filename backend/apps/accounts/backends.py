from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend


class RoleBackend(ModelBackend):
    """Standard model backend that loads the role with the user, since almost every request
    needs the user's permissions. Deactivated users stop being authenticated immediately."""

    def get_user(self, user_id):
        user_model = get_user_model()
        user = user_model._default_manager.select_related("role").filter(pk=user_id).first()
        return user if user and self.user_can_authenticate(user) else None
