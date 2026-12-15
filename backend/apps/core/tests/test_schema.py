from django.core.management import call_command


def test_openapi_schema_generates_without_warnings(tmp_path):
    """The frontend's TypeScript types are generated from this schema, so it must stay clean."""
    target = tmp_path / "schema.yml"
    call_command("spectacular", file=str(target), validate=True, fail_on_warn=True)
    assert "/api/v1/users/" in target.read_text()


def test_an_invitation_may_leave_the_name_out_but_a_user_always_has_one():
    from drf_spectacular.generators import SchemaGenerator

    schemas = SchemaGenerator().get_schema(request=None, public=True)["components"]["schemas"]
    assert "display_name" not in schemas["UserRequest"].get("required", [])
    assert "display_name" in schemas["User"]["required"]
