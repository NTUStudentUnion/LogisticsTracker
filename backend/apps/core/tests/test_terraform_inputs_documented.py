"""The Terraform module's inputs, its README and its example variable file name the same variables.

`deploy/gcp/terraform/variables.tf` is the authority. `README.md` documents each input in a table
under "Inputs", and `terraform.tfvars.example` shows each one (commented out, with the value it
already has, except the few that are required). Nothing but a person reading all three notices when
a variable is added, renamed or removed in one and not the others, so this test reads them as text
and fails with the names that differ.

Like `test_deploy_contract.py` it needs the whole repository, and is skipped where only `backend/`
is mounted.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
TERRAFORM = ROOT / "deploy" / "gcp" / "terraform"
pytestmark = pytest.mark.skipif(
    not (TERRAFORM / "variables.tf").exists(),
    reason="deploy/ is not mounted here",
)

REQUIRED = {"project_id", "github_repository", "smtp_host"}


def read(name: str) -> str:
    return (TERRAFORM / name).read_text(encoding="utf-8")


def declared_variables() -> set[str]:
    names = set(re.findall(r'^variable "([a-z][a-z0-9_]*)" \{', read("variables.tf"), re.M))
    assert len(names) > 20, "the pattern no longer finds the variables: update this test"
    return names


def documented_inputs() -> set[str]:
    """The first column of the tables between "## Inputs" and "## Outputs" in the README."""
    section = re.search(r"^## Inputs\n(.*?)^## Outputs", read("README.md"), re.S | re.M)
    assert section, "README.md has no Inputs section followed by Outputs: update this test"
    return set(re.findall(r"^\| `([a-z][a-z0-9_]*)` \|", section.group(1), re.M))


def example_names() -> set[str]:
    """Every `name = value` line of the example, active or commented out.

    A commented-out assignment is `# name = value`, with one space after the hash. An explanatory
    comment never starts with an identifier followed by `=`, which is what tells them apart.
    """
    text = read("terraform.tfvars.example")
    return set(re.findall(r"^(?:# )?([a-z][a-z0-9_]*)\s*=(?!=)", text, re.M))


def test_the_readme_documents_exactly_the_inputs_that_exist():
    declared, documented = declared_variables(), documented_inputs()
    assert documented == declared, (
        f"in variables.tf but not in README.md's tables: {sorted(declared - documented)}; "
        f"in README.md's tables but not in variables.tf: {sorted(documented - declared)}"
    )


def test_the_example_variable_file_shows_exactly_the_inputs_that_exist():
    declared, shown = declared_variables(), example_names()
    assert shown == declared, (
        f"in variables.tf but not in terraform.tfvars.example: {sorted(declared - shown)}; "
        f"in terraform.tfvars.example but not in variables.tf: {sorted(shown - declared)}"
    )


def test_the_inputs_without_a_default_are_the_ones_the_guides_call_required():
    text = read("variables.tf")
    without_default = {
        match.group(1)
        for match in re.finditer(r'^variable "([a-z][a-z0-9_]*)" \{\n(.*?)^\}', text, re.S | re.M)
        if not re.search(r"^  default\s*=", match.group(2), re.M)
    }
    assert without_default == REQUIRED, sorted(without_default)
    sentence = "project_id, github_repository and smtp_host"
    for guide in ("README.md", "terraform.tfvars.example"):
        assert sentence in read(guide).replace("`", ""), (
            f"{guide} does not say which inputs are required"
        )
