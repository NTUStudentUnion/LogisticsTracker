"""OpenAPI description of our session authentication (loaded by AccountsConfig.ready)."""

from drf_spectacular.extensions import OpenApiAuthenticationExtension


class SessionAuthentication401Scheme(OpenApiAuthenticationExtension):
    target_class = "apps.accounts.authentication.SessionAuthentication401"
    name = "sessionAuth"

    def get_security_definition(self, auto_schema):
        return {"type": "apiKey", "in": "cookie", "name": "logistics_session"}


# Fields that a request may leave out but every response carries. drf-spectacular takes "required"
# from the serializer field, which is the same object in both directions, so it would mark these
# optional in the responses too; this puts them back in the response components' `required` lists.
ALWAYS_IN_RESPONSES = {
    # An invitation may leave the name out (one is guessed from the email); a user always has one.
    "User": ["display_name"],
}


def always_in_responses(result, generator, request, public):
    """drf-spectacular postprocessing hook (SPECTACULAR_SETTINGS["POSTPROCESSING_HOOKS"])."""
    schemas = result.get("components", {}).get("schemas", {})
    for component, fields in ALWAYS_IN_RESPONSES.items():
        schema = schemas.get(component)
        if schema is None:
            continue
        required = schema.setdefault("required", [])
        required.extend(field for field in fields if field not in required)
        required.sort()
    return result
