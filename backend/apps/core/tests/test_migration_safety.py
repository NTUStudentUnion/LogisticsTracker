"""A migration must be safe to run while the previous release is still serving.

The deploy pipeline applies migrations (the `migrate` job) *before* traffic moves to the new
revision, and a rollback leaves the new schema under the old code. Either way the code that does
not know the migration runs against the schema that does. So a migration may only **expand** the
schema: add a table, add a column the old code can leave out, add an index. Removing or renaming
something, or tightening a column, is **contract** work for a later release, once no revision that
uses the old shape can still be running.

This test reads every migration file (no database) and refuses the operations that break the old
code, unless the migration carries a marker comment that says why it is safe:

    # deploy-safe: no release since 1.4 reads item.legacy_code, so dropping it breaks nothing

Migrations that existed before the rule are listed in GRANDFATHERED. Nothing was deployed when it
was introduced, so they cannot hurt a running release; never add a name to that list.
"""

import ast
import re
from pathlib import Path

import pytest

APPS = Path(__file__).resolve().parents[2]

GRANDFATHERED = frozenset(
    {
        "accounts/0001_initial",
        "accounts/0002_user_theme",
        "accounts/0003_accesstoken",
        "audit/0001_initial",
        "audit/0002_auditentry_via",
        "catalog/0001_initial",
        "core/0001_initial",
        "inventory/0001_initial",
        "inventory/0002_itemimage",
        "loans/0001_initial",
        "notifications/0001_initial",
        "storage/0001_initial",
    }
)

# Operations the old code cannot notice. AddField is on its own list below: it depends on the field.
HARMLESS = frozenset(
    {
        "CreateModel",  # a new table
        "AddIndex",
        "RemoveIndex",
        "RenameIndex",
        "RemoveConstraint",  # loosens
        "AlterModelOptions",  # no SQL
        "AlterModelManagers",  # no SQL
    }
)

# Why each operation that is not harmless needs a marker. Anything not named here (a third-party
# operation, say) is refused with the generic reason: nobody has decided it is safe.
REASONS = {
    "RemoveField": "the old code still selects and writes the column",
    "DeleteModel": "the old code still reads and writes the table",
    "RenameField": "the old code still uses the old column name",
    "RenameModel": "the old code still uses the old table name",
    "AlterModelTable": "the old code still uses the old table name",
    "AlterField": "it may narrow the type, add NOT NULL or drop a default the old code relies on",
    "AddConstraint": "the old code may write rows that break it",
    "AlterUniqueTogether": "the old code may write rows that break it",
    "AlterIndexTogether": "it replaces indexes the old code's queries may use",
    "RunPython": "a data migration runs while the old code is writing",
    "RunSQL": "raw SQL runs while the old code is using the tables",
    "SeparateDatabaseAndState": "the database and the models no longer say the same thing",
}

MARKER = re.compile(r"^[ \t]*#[ \t]*deploy-safe:[ \t]*(?P<reason>\S.*?)[ \t]*$", re.MULTILINE)
MIN_REASON_LENGTH = 15  # "ok" is not a reason


def _name(node: ast.expr) -> str:
    """`migrations.AddField` and `AddField` are both "AddField"."""
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return ast.unparse(node)


def _operations(tree: ast.Module) -> list[ast.expr] | None:
    """The elements of `Migration.operations`, or None if it is not a plain list."""
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "Migration":
            for statement in node.body:
                if (
                    isinstance(statement, ast.Assign)
                    and any(getattr(t, "id", None) == "operations" for t in statement.targets)
                    and isinstance(statement.value, ast.List)
                ):
                    return statement.value.elts
    return None


def _added_field_problem(call: ast.Call) -> str | None:
    """Why an AddField is not safe, or None. A column is safe to add if the old code can leave it
    out of its INSERTs: it allows NULL, or has a default *in the database* (`db_default`). A Python
    `default` alone is not enough: Django fills existing rows with it and then drops it from the
    column, so the old code's INSERT fails with a NOT NULL violation."""
    field = next((k.value for k in call.keywords if k.arg == "field"), None)
    if field is None and len(call.args) >= 3:
        field = call.args[2]
    if not isinstance(field, ast.Call):
        return "its field could not be read"
    if _name(field.func) == "ManyToManyField":
        return None  # a table of its own, no column
    options = {k.arg: k.value for k in field.keywords}
    null = options.get("null")
    if isinstance(null, ast.Constant) and null.value is True:
        return None
    if "db_default" in options:
        return None
    return (
        "a NOT NULL column without `db_default` makes the old code's INSERTs fail "
        "(`default=` alone is dropped from the column once existing rows are filled)"
    )


def problems(source: str) -> list[str]:
    """What is unsafe in a migration's source, or an empty list if it is fine or marked."""
    marked = [m.group("reason") for m in MARKER.finditer(source)]
    if any(len(reason) >= MIN_REASON_LENGTH for reason in marked):
        return []

    tree = ast.parse(source)
    operations = _operations(tree)
    if operations is None:
        found = ["`operations` is not a plain list, so it could not be read"]
    else:
        found = []
        for operation in operations:
            if not isinstance(operation, ast.Call):
                found.append(
                    f"{ast.unparse(operation)}: not an operation call, so it could not be read"
                )
                continue
            name = _name(operation.func)
            if name in HARMLESS:
                continue
            if name == "AddField":
                reason = _added_field_problem(operation)
            else:
                reason = REASONS.get(name, "nobody has decided it is safe for the old code")
            if reason:
                found.append(f"{name}: {reason}")
    if found and marked:
        found.append(
            f"the deploy-safe marker needs a reason of at least {MIN_REASON_LENGTH} characters"
        )
    return found


def migration_files() -> dict[str, Path]:
    return {
        f"{path.parent.parent.name}/{path.stem}": path
        for path in sorted(APPS.glob("*/migrations/[0-9]*.py"))
    }


HELP = """
A migration runs while the previous release is still serving, and a rollback leaves it under the old
code, so it may only expand the schema (see backend/AGENTS.md, "Migrations must be safe for the
previous release"). Split the change over two releases: add the new shape now and remove the old one
in a later release. A new NOT NULL column needs `db_default=` (or `null=True`). If the migration
really is safe, say why on a line of its own: `# deploy-safe: <reason>`.
"""


# --- The migrations in the repository ------------------------------------------------------------
def test_the_grandfathered_migrations_are_found():
    """Guards the discovery: a wrong path would make the next test check nothing at all."""
    assert set(migration_files()) >= GRANDFATHERED


def test_every_migration_is_safe_for_the_release_that_is_still_serving():
    unsafe = {
        name: found
        for name, path in migration_files().items()
        if name not in GRANDFATHERED and (found := problems(path.read_text(encoding="utf-8")))
    }
    report = "\n".join(
        f"  {name}\n" + "\n".join(f"    - {p}" for p in found) for name, found in unsafe.items()
    )
    assert not unsafe, f"Unsafe migrations:\n{report}\n{HELP}"


# --- The checker itself (what it must refuse, and what it must let through) -----------------------
def migration(*operations: str, comment: str = "") -> str:
    body = ",\n        ".join(operations)
    return (
        "from django.db import migrations, models\n\n"
        f"{comment}\n"
        "class Migration(migrations.Migration):\n"
        "    dependencies = [('app', '0001_initial')]\n"
        f"    operations = [\n        {body},\n    ]\n"
    )


def add_field(field: str) -> str:
    return f"migrations.AddField(model_name='item', name='extra', field={field})"


SAFE = {
    "a new table": "migrations.CreateModel(name='Thing', fields=[('id', models.AutoField())])",
    "a nullable column": add_field("models.CharField(max_length=10, null=True)"),
    "a nullable foreign key": add_field(
        "models.ForeignKey(null=True, to='app.thing', on_delete=models.SET_NULL)"
    ),
    "a column with a database default": add_field("models.CharField(max_length=10, db_default='')"),
    "a many-to-many": add_field("models.ManyToManyField(to='app.thing')"),
    "an index": (
        "migrations.AddIndex(model_name='item', index=models.Index(fields=['a'], name='i'))"
    ),
    "dropping an index": "migrations.RemoveIndex(model_name='item', name='i')",
    "dropping a constraint": "migrations.RemoveConstraint(model_name='item', name='c')",
    "model options": "migrations.AlterModelOptions(name='item', options={})",
}

UNSAFE = {
    "RemoveField": "migrations.RemoveField(model_name='item', name='old')",
    "DeleteModel": "migrations.DeleteModel(name='Item')",
    "RenameField": "migrations.RenameField(model_name='item', old_name='a', new_name='b')",
    "RenameModel": "migrations.RenameModel(old_name='Item', new_name='Thing')",
    "AlterModelTable": "migrations.AlterModelTable(name='item', table='thing')",
    "AlterField": "migrations.AlterField(model_name='item', name='a', field=models.CharField())",
    "AddConstraint": (
        "migrations.AddConstraint(model_name='item', "
        "constraint=models.UniqueConstraint(fields=['a'], name='u'))"
    ),
    "AlterUniqueTogether": (
        "migrations.AlterUniqueTogether(name='item', unique_together={('a', 'b')})"
    ),
    "RunPython": "migrations.RunPython(lambda apps, editor: None)",
    "RunSQL": "migrations.RunSQL('UPDATE item SET a = 1')",
    "SeparateDatabaseAndState": "migrations.SeparateDatabaseAndState()",
    "a third-party operation": "CreateExtension('citext')",
    "a NOT NULL column with only a Python default": add_field(
        "models.CharField(max_length=10, default='')"
    ),
    "a NOT NULL column without any default": add_field("models.IntegerField()"),
    "a NOT NULL column filled once (preserve_default)": (
        "migrations.AddField(model_name='item', name='extra', "
        "field=models.IntegerField(default=0), preserve_default=False)"
    ),
    "a column with null=False": add_field("models.CharField(max_length=10, null=False)"),
    "a positional field that is not a call": "migrations.AddField('item', 'extra', some_field)",
}


@pytest.mark.parametrize("operation", SAFE.values(), ids=SAFE.keys())
def test_the_checker_lets_an_expansion_through(operation):
    assert problems(migration(operation)) == []


@pytest.mark.parametrize("operation", UNSAFE.values(), ids=UNSAFE.keys())
def test_the_checker_refuses_what_the_old_code_cannot_live_with(operation):
    assert problems(migration(operation))


def test_one_unsafe_operation_among_safe_ones_is_enough():
    source = migration(SAFE["a new table"], UNSAFE["RemoveField"], SAFE["an index"])
    assert [p.split(":")[0] for p in problems(source)] == ["RemoveField"]


def test_the_known_example_is_caught():
    """audit 0002 added `via` as NOT NULL with a Python default only, so code from before it could
    not write an audit entry once it was applied (see deploy/gcp/README.md, "Migrations and the
    previous revision"). Nothing was deployed, so the migration is grandfathered, but it is what the
    rule is for."""
    source = migration(
        "migrations.AddField(model_name='auditentry', name='via', "
        "field=models.CharField(blank=True, default='', max_length=80))"
    )
    (problem,) = problems(source)
    assert "db_default" in problem


@pytest.mark.parametrize("operation", [UNSAFE["RemoveField"], UNSAFE["RunPython"]])
def test_a_marker_with_a_reason_accepts_the_migration(operation):
    reason = "# deploy-safe: no release since 1.4 reads this column, see the 1.4 notes"
    assert problems(migration(operation, comment=reason)) == []


@pytest.mark.parametrize(
    "comment",
    [
        "# deploy-safe:",
        "# deploy-safe: ok",
        "# deploy-safe:    short",
        "# deploy safe: this migration is fine because of reasons",
        "x = '# deploy-safe: not a comment, just a string that is long enough'",
    ],
    ids=["empty", "too short", "padding only", "misspelt", "inside a string"],
)
def test_a_marker_without_a_real_reason_does_not_count(comment):
    assert problems(migration(UNSAFE["RemoveField"], comment=comment))


def test_a_marker_that_is_too_short_says_so():
    found = problems(migration(UNSAFE["RemoveField"], comment="# deploy-safe: ok"))
    assert any("at least" in p for p in found)


def test_operations_that_cannot_be_read_are_refused_not_ignored():
    unreadable = (
        "from django.db import migrations\n\n"
        "class Migration(migrations.Migration):\n"
        "    operations = build_operations()\n"
    )
    assert problems(unreadable)
    assert problems(migration("*more_operations"))
