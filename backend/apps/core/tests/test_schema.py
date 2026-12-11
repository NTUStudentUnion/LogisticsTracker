from django.core.management import call_command


def test_openapi_schema_generates_without_warnings(tmp_path):
    """The frontend's TypeScript types are generated from this schema, so it must stay clean."""
    target = tmp_path / "schema.yml"
    call_command("spectacular", file=str(target), validate=True, fail_on_warn=True)
    assert "/api/v1/users/" in target.read_text()
