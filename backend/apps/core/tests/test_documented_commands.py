"""The commands the documents and scripts tell people to run survive a checkout path with a space.

This repository's own path has one (`D:\\Web Projects\\...`), as do many people's. Two habits break
there, and neither shows until someone with a space in their path copies the command:

* a command line with a path in it kept in a variable and expanded unquoted
  (`TF="docker run ... -v $PWD/x:/w ..."` then `$TF fmt`): the shell splits the expansion at every
  space, so Docker is handed half a path (`docker: invalid reference format: repository name (...)
  must be lowercase`). A shell function, which quotes each argument itself, does not have the
  problem. (A variable of fixed words, such as `COMPOSE="docker compose -f compose.prod.yaml"` in
  `deploy/backup.sh`, has no path in it and is left alone);
* `$PWD`, `${PWD}` or `$(pwd)` outside double quotes in a command (`-v $PWD:/repo`).

The check reads Markdown, shell scripts and workflows as text, so it needs the whole repository: it
is skipped where only `backend/` is mounted (the dev `api` container) and runs in CI, and with the
repository mounted (deploy/gcp/AGENTS.md, "CI and Dependabot").
"""

import re

import pytest

from apps.core.tests.test_tool_pins import TOOLS, relative, repository_files

pytestmark = pytest.mark.skipif(
    not (TOOLS / "Dockerfile").exists(),
    reason=".github/ is not mounted here",
)

SUFFIXES = {".md", ".sh", ".yml", ".yaml"}
# A command line kept in a variable with something expanded into it, as in
# NAME="docker run -v $PWD/x ..." (or single quotes). The expansion is where a path with a space
# gets in; a variable of fixed words, such as COMPOSE="docker compose -f compose.prod.yaml", is
# meant to be split and has no path in it.
DOCKER_IN_A_VARIABLE = re.compile(r"""\b[A-Za-z_][A-Za-z0-9_]*=\s*["']docker\s[^"']*\$""")
# The working directory, however it is spelt (the legacy backtick form is left out: in Markdown a
# backticked `pwd` is far more likely to be prose than a command substitution).
WORKING_DIRECTORY = re.compile(r"\$PWD\b|\$\{PWD\}|\$\(\s*pwd\s*\)")


def documented_files():
    for path, text in repository_files():
        if path.suffix.lower() in SUFFIXES:
            yield path, text


def inside_double_quotes(line: str, position: int) -> bool:
    """Whether `position` falls inside a double-quoted string, by counting the quotes before it.

    A heuristic for one physical line (a quoted string that spans lines is not seen), which is
    enough for `docker run -v "$PWD:/repo"` and strict enough to refuse `-v $PWD:/repo`.
    """
    return line[:position].replace('\\"', "").count('"') % 2 == 1


def variable_command_lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if DOCKER_IN_A_VARIABLE.search(line)]


def unquoted_working_directories(text: str) -> list[str]:
    found = []
    for line in text.splitlines():
        for match in WORKING_DIRECTORY.finditer(line):
            if not inside_double_quotes(line, match.start()):
                found.append(line.strip())
                break
    return found


def test_the_walk_reads_the_documents_and_the_scripts():
    names = {relative(path) for path, _ in documented_files()}
    assert {"AGENTS.md", "deploy/gcp/terraform/README.md", ".github/workflows/ci.yml"} <= names
    assert "deploy/gcp/release.sh" in names


def test_no_document_keeps_a_docker_command_line_in_a_variable():
    bad = {
        relative(path): lines
        for path, text in documented_files()
        if (lines := variable_command_lines(text))
    }
    assert not bad, (
        "A command line with a path in it, kept in a variable, is split at every space when it "
        f"is expanded, so it fails in a checkout whose path has one. Use a shell function: {bad}"
    )


def test_every_working_directory_in_a_command_is_quoted():
    bad = {
        relative(path): lines
        for path, text in documented_files()
        if (lines := unquoted_working_directories(text))
    }
    assert not bad, (
        f'Quote the working directory ("$PWD/..."), or a path with a space breaks: {bad}'
    )


def test_the_guesses_that_find_these_work():
    # The documented form, and the helper that replaced it.
    old = 'TF="docker run --rm -v $PWD/deploy/gcp/terraform:/w -w /w image"'
    new = 'tf() { docker run --rm -v "$PWD/deploy/gcp/terraform:/w" -w /w image "$@"; }'
    assert variable_command_lines(old) == [old]
    assert variable_command_lines(new) == []
    assert variable_command_lines('echo "docker run"') == []
    # Fixed words only (deploy/backup.sh): split on purpose, and no path in it to break.
    assert variable_command_lines('COMPOSE="docker compose -f compose.prod.yaml"') == []
    # Unquoted: refused, whether in a string that is later split or bare.
    assert unquoted_working_directories("docker run -v $PWD:/repo image") == [
        "docker run -v $PWD:/repo image"
    ]
    assert unquoted_working_directories("docker run -v $(pwd):/repo image")
    assert unquoted_working_directories("docker run -v ${PWD}:/repo image")
    # Quoted: accepted, in the several ways the documents write it.
    assert unquoted_working_directories('docker run -v "$PWD:/repo" image') == []
    assert unquoted_working_directories('docker run -v "$(pwd)":/repo image') == []
    assert unquoted_working_directories('run: docker run -v "$PWD:/mnt" -w /mnt "$(sh x)"') == []
    assert unquoted_working_directories("no working directory here") == []
