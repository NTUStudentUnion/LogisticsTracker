"""Every tool version CI and the documented commands use has one home that Dependabot reads.

Dependabot proposes updates for what it can parse: literal `FROM image:tag` lines in a Dockerfile,
the `image:` of a Compose service, GitHub Actions `uses:`, Terraform providers, npm and uv. It does
not read an image typed inside a workflow, and it cannot read a version typed in a Markdown file.
So a tool version written in either place is silently frozen while everything it was copied from
moves on.

The rule these tests hold:

* the Terraform CLI, actionlint and ShellCheck are pinned in `.github/ci-tools/Dockerfile`, and
  nowhere else (workflows and documents ask `.github/ci-tools/image.sh` for the image);
* the PostgreSQL that CI runs is the `db` service of `compose.yaml` (CI starts that service), and
  `compose.prod.yaml` names the same image;
* the pinned Terraform satisfies `required_version` in `deploy/gcp/terraform/versions.tf`, and the
  guides' "Terraform X or newer" says what that constraint says;
* Dependabot is told to look at every Dockerfile and Compose file in the repository, and the uv that
  the two Python images copy in is a `FROM` stage it can read (not a `COPY --from=image:tag`).

They read the repository as text, so they need the whole repository: they are skipped where only
`backend/` is mounted (the dev `api` container) and run in CI, and with the repository mounted
(deploy/gcp/AGENTS.md, "CI and Dependabot"). PyYAML comes with drf-spectacular.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[4]
TOOLS = ROOT / ".github" / "ci-tools"
WORKFLOWS = ROOT / ".github" / "workflows"
THIS_FILE = Path(__file__).resolve()
pytestmark = pytest.mark.skipif(
    not (TOOLS / "Dockerfile").exists() or not (WORKFLOWS / "ci.yml").exists(),
    reason=".github/ is not mounted here",
)

# The tools the tracked file must pin. A tool removed from it (or one that stops being used) fails
# a test below, so this list is the one thing to edit when a tool is added.
EXPECTED_TOOLS = {"terraform", "actionlint", "shellcheck"}

# The repository is read for stray pins, except what is generated, vendored or binary.
SKIPPED_DIRECTORIES = {
    ".git",
    ".terraform",
    ".venv",
    "__pycache__",
    "node_modules",
    "dist",
    "staticfiles",
    ".pytest_cache",
    ".ruff_cache",
}
SKIPPED_FILES = {"yarn.lock", "uv.lock", ".terraform.lock.hcl", "schema.d.ts", "schema.yml"}
# The git-ignored reference folder may exist locally; it is not part of the repository.
SKIPPED_PREFIXES = ("docs/reference/",)
BINARY_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".ico",
    ".woff",
    ".woff2",
    ".ttf",
    ".otf",
    ".xlsx",
}


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def relative(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def repository_files():
    """Every text file of the repository that could hold a hand-typed pin."""
    for directory, names, files in os.walk(ROOT):
        names[:] = sorted(name for name in names if name not in SKIPPED_DIRECTORIES)
        for file in sorted(files):
            path = Path(directory) / file
            if (
                file in SKIPPED_FILES
                or path.suffix.lower() in BINARY_SUFFIXES
                or relative(path).startswith(SKIPPED_PREFIXES)
            ):
                continue
            try:
                yield path, read(path)
            except (UnicodeDecodeError, OSError):
                continue  # not text


# --- the tracked file ---------------------------------------------------------------------------

FROM_LINE = re.compile(r"^FROM\s+(?P<image>\S+)\s+AS\s+(?P<name>[a-z0-9-]+)\s*$")
LITERAL_TAG = re.compile(r"^[A-Za-z0-9][\w.-]*$")


def pinned_tools() -> dict[str, tuple[str, str]]:
    """Tool name to (image repository, tag), from `FROM <image>:<tag> AS <name>` lines."""
    dockerfile = relative(TOOLS / "Dockerfile")
    tools: dict[str, tuple[str, str]] = {}
    for number, line in enumerate(read(TOOLS / "Dockerfile").splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = FROM_LINE.match(line)
        assert match, f"{dockerfile}:{number} is not `FROM <image>:<tag> AS <name>`"
        repository, _, tag = match["image"].partition("@")[0].rpartition(":")
        assert repository and "/" not in tag, f"line {number}: {match['image']} has no tag"
        assert LITERAL_TAG.match(tag) and tag != "latest", f"line {number}: the tag must be literal"
        assert "$" not in match["image"], f"line {number}: Dependabot cannot resolve a variable"
        assert match["name"] not in tools, f"line {number}: {match['name']} is named twice"
        tools[match["name"]] = (repository, tag)
    return tools


def test_the_tracked_file_pins_exactly_the_tools_that_are_used():
    assert set(pinned_tools()) == EXPECTED_TOOLS


def test_every_pinned_tool_is_asked_for_by_a_workflow():
    workflows = "\n".join(read(path) for path in WORKFLOWS.glob("*.yml"))
    asked = set(re.findall(r"image\.sh\s+(?:--tag\s+)?([a-z0-9][a-z0-9-]*)", workflows))
    # A pin nothing uses would rot, and a tool nobody pinned would fail when the workflow ran.
    assert asked == EXPECTED_TOOLS


def test_everything_asked_of_the_helper_is_pinned():
    pinned = set(pinned_tools())
    for path, text in repository_files():
        if path == THIS_FILE:
            continue
        for name in re.findall(r"ci-tools/image\.sh\s+(?:--tag\s+)?([a-z0-9][a-z0-9-]*)", text):
            assert name in pinned, f"{relative(path)} asks image.sh for {name}, which is not pinned"


@pytest.mark.skipif(shutil.which("sh") is None, reason="no POSIX shell")
def test_the_helper_prints_what_the_tracked_file_pins():
    shell = shutil.which("sh")

    def ask(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(  # noqa: S603 (a fixed command; the arguments are in this file)
            [shell, str(TOOLS / "image.sh"), *args], capture_output=True, text=True, check=False
        )

    for name, (repository, tag) in pinned_tools().items():
        assert ask(name).stdout.strip() == f"{repository}:{tag}"
        assert ask("--tag", name).stdout.strip() == tag
    unknown = ask("no-such-tool")
    assert unknown.returncode == 1 and unknown.stdout == ""
    assert ask().returncode == 2
    assert ask("Not A Name").returncode == 2


# --- nothing else types a pin -------------------------------------------------------------------


def test_no_tool_is_pinned_anywhere_but_the_tracked_file():
    tagged = [
        re.compile(re.escape(repository) + r":[A-Za-z0-9][\w.-]*")
        for repository, _ in pinned_tools().values()
    ]
    stray = []
    for path, text in repository_files():
        if path in (TOOLS / "Dockerfile", THIS_FILE):
            continue
        for pattern in tagged:
            stray += [f"{relative(path)}: {hit}" for hit in pattern.findall(text)]
    assert not stray, (
        "tool images are pinned by hand outside .github/ci-tools/Dockerfile, where Dependabot "
        f"cannot see them (use `sh .github/ci-tools/image.sh NAME`): {stray}"
    )


def logical_lines(text: str):
    """Lines of a workflow with backslash continuations joined and whole-line comments dropped."""
    for line in text.replace("\\\n", " ").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            yield line


def literal_images(line: str) -> list[str]:
    """The `name:tag` words of a line that look like an image (not a port, a path or a variable)."""
    found = []
    for word in re.split(r"""[\s'"`]+""", line):
        if word.startswith(("-", "/", ".")) or re.search(r"[$={}()*|;&<>]", word):
            continue
        name, _, tag = word.rpartition(":")
        if not name or not tag or name == "localhost" or re.fullmatch(r"[\d.]+", name):
            continue
        if re.fullmatch(r"[a-z0-9][a-z0-9._/-]*", name) and re.fullmatch(
            r"[A-Za-z0-9][\w.-]*", tag
        ):
            found.append(word)
    return found


DOCKER_USE = re.compile(r"\bdocker\s+(?:run|pull|create|build)\b|^\s*(?:image|container):")


def test_workflows_type_no_image_of_their_own():
    # A `uses: owner/action@v7` is Dependabot's to update, and `IMAGE: name:ci` is a name the
    # workflow gives to an image it builds. What is left are images pulled by name from `docker run`
    # lines and from `image:` / `container:` keys, which Dependabot does not read.
    found = []
    for workflow in sorted(WORKFLOWS.glob("*.yml")):
        for line in logical_lines(read(workflow)):
            if DOCKER_USE.search(line):
                found += [f"{workflow.name}: {image}" for image in literal_images(line)]
    assert not found, f"workflows must not name an image by hand: {found}"


def test_the_guesses_that_find_images_work():
    # The scanner above is a heuristic: show what it flags and what it leaves alone.
    assert literal_images("        image: postgres:18-alpine") == ["postgres:18-alpine"]
    assert literal_images("docker run --rm -w /repo rhysd/actionlint:1.7.12 -color") == [
        "rhysd/actionlint:1.7.12"
    ]
    assert literal_images('docker run -v "$PWD:/repo" -p 5432:5432 -e PORT=8080 "$IMAGE"') == []
    assert literal_images("docker run --network host http://127.0.0.1:8080 localhost:5432") == []
    assert literal_images('docker run "$(sh .github/ci-tools/image.sh actionlint)" -color') == []


# --- the PostgreSQL CI runs ---------------------------------------------------------------------


def compose_services(name: str) -> dict:
    return yaml.safe_load(read(ROOT / name))["services"]


def ci_jobs() -> dict:
    return yaml.safe_load(read(WORKFLOWS / "ci.yml"))["jobs"]


def test_compose_files_name_the_same_postgres_and_ci_starts_that_one():
    development = compose_services("compose.yaml")["db"]["image"]
    production = compose_services("compose.prod.yaml")["db"]["image"]
    assert development == production
    assert re.fullmatch(r"postgres:\d+(\.\d+)*(-[a-z]+)?", development), development

    needing_a_database = {
        name: job
        for name, job in ci_jobs().items()
        if ":5432/" in str(job.get("env", {}).get("DATABASE_URL"))
    }
    assert needing_a_database, "no CI job connects to PostgreSQL any more: update this test"
    for name, job in needing_a_database.items():
        assert "services" not in job, f"job {name}: a service container is a second home"
        starts = [
            step["run"]
            for step in job["steps"]
            if re.search(r"docker compose up\b.*\bdb\b", step.get("run", ""))
        ]
        assert starts, f"job {name} uses PostgreSQL but does not start compose.yaml's db service"


def test_the_database_url_in_ci_is_what_the_dev_db_service_publishes():
    db = compose_services("compose.yaml")["db"]
    defaults = {key: re.search(r":-([^}]+)}", value)[1] for key, value in db["environment"].items()}
    urls = {
        job["env"]["DATABASE_URL"]
        for job in ci_jobs().values()
        if "DATABASE_URL" in job.get("env", {})
    }
    assert db["ports"] == ["127.0.0.1:5432:5432"]
    expected = (
        f"postgres://{defaults['POSTGRES_USER']}:{defaults['POSTGRES_PASSWORD']}"
        f"@127.0.0.1:5432/{defaults['POSTGRES_DB']}"
    )
    assert urls == {expected}, urls


# --- Terraform ----------------------------------------------------------------------------------


def version_tuple(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


def pad(version: tuple[int, ...], length: int = 3) -> tuple[int, ...]:
    return version + (0,) * (length - len(version))


def required_version() -> list[tuple[str, tuple[int, ...]]]:
    text = read(ROOT / "deploy" / "gcp" / "terraform" / "versions.tf")
    constraint = re.search(r'required_version\s*=\s*"([^"]+)"', text)
    assert constraint, "versions.tf has no required_version"
    parsed = []
    for part in constraint[1].split(","):
        match = re.fullmatch(r"\s*(>=|<)\s*(\d+(?:\.\d+)*)\s*", part)
        assert match, f"required_version has {part!r}: this test only knows >= and <"
        parsed.append((match[1], version_tuple(match[2])))
    return parsed


def test_the_pinned_terraform_satisfies_the_modules_required_version():
    _, tag = pinned_tools()["terraform"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", tag), "Terraform is pinned to a full version"
    pinned = pad(version_tuple(tag))
    for operator, bound in required_version():
        ok = pinned >= pad(bound) if operator == ">=" else pinned < pad(bound)
        assert ok, f"Terraform {tag} breaks required_version {operator} {bound}"


def test_the_guides_state_the_minimum_terraform_that_versions_tf_requires():
    # "Terraform 1.9 or newer" is how the guides say `>= 1.9.0`.
    minimum = next(bound for operator, bound in required_version() if operator == ">=")
    shortest = list(pad(minimum))
    while len(shortest) > 2 and shortest[-1] == 0:
        shortest.pop()
    want = ".".join(map(str, shortest))
    for guide in (
        ROOT / "deploy" / "gcp" / "README.md",
        ROOT / "deploy" / "gcp" / "terraform" / "README.md",
    ):
        found = re.findall(r"Terraform (\d+(?:\.\d+)*) or newer", read(guide))
        assert found, f"{relative(guide)} no longer says which Terraform it needs"
        assert set(found) == {want}, f"{relative(guide)} says {found}; versions.tf requires {want}"


# --- Dependabot reads all of it -----------------------------------------------------------------


def dependabot_updates() -> list[dict]:
    return yaml.safe_load(read(ROOT / ".github" / "dependabot.yml"))["updates"]


def dependabot_directories(ecosystem: str) -> set[str]:
    directories: set[str] = set()
    for update in dependabot_updates():
        if update["package-ecosystem"] == ecosystem:
            directories |= set(update.get("directories") or [update["directory"]])
    return directories


def test_dependabot_looks_in_every_directory_that_holds_a_dockerfile():
    holders = {
        "/" + relative(path.parent) if path.parent != ROOT else "/"
        for path, _ in repository_files()
        if re.search(r"dockerfile|containerfile", path.name, re.I)
    }
    assert {"/.github/ci-tools", "/deploy/gcp", "/backend", "/frontend"} <= holders, holders
    missing = holders - dependabot_directories("docker")
    assert not missing, f"dependabot.yml has no docker entry for {sorted(missing)}"


def test_dependabot_reads_the_compose_files():
    # Dependabot's own pattern for a Compose file name (dependabot-core, docker_compose).
    pattern = re.compile(r"(docker-)?compose(-[\w]+)?(?>\.[\w-]+)?\.ya?ml", re.I)
    compose_files = [path for path, _ in repository_files() if pattern.fullmatch(path.name)]
    assert {path.name for path in compose_files} == {"compose.yaml", "compose.prod.yaml"}
    assert all(path.parent == ROOT for path in compose_files)
    assert "/" in dependabot_directories("docker-compose")


def test_the_ci_tools_get_a_pull_request_of_their_own_named_ci():
    entry = next(u for u in dependabot_updates() if u.get("directory") == "/.github/ci-tools")
    assert entry["package-ecosystem"] == "docker"
    assert entry["commit-message"]["prefix"] == "ci"


# --- uv in the Dockerfiles ----------------------------------------------------------------------


def dockerfiles() -> dict[str, str]:
    return {
        relative(path): text
        for path, text in repository_files()
        if re.search(r"dockerfile", path.name, re.I)
    }


def test_a_dockerfile_copies_from_a_stage_never_from_an_image_by_name():
    # Dependabot reads `FROM image:tag` lines and does not read the image named in `COPY --from=`
    # (dependabot-core's docker file parser has no COPY handling), so a version written there is
    # frozen. A tool copied out of an image is a stage of its own: `FROM image:tag AS uv`.
    problems = []
    for name, text in dockerfiles().items():
        stages = {
            stage.lower() for stage in re.findall(r"^FROM\s.*\bAS\s+(\S+)\s*$", text, re.M | re.I)
        }
        for source in re.findall(r"^\s*COPY\s[^\n]*?--from=(\S+)", text, re.M):
            if source.lower() not in stages:
                problems.append(f"{name}: COPY --from={source}")
    assert not problems, f"name a stage, not an image, so Dependabot can see it: {problems}"


def test_the_dockerfiles_that_install_python_packages_name_one_uv():
    found = {
        name: re.search(r"^FROM ghcr\.io/astral-sh/uv:(\S+) AS uv\s*$", text, re.M)
        for name, text in dockerfiles().items()
        if name in ("backend/Dockerfile", "deploy/gcp/Dockerfile")
    }
    assert set(found) == {"backend/Dockerfile", "deploy/gcp/Dockerfile"}
    assert all(found.values()), f"each needs `FROM ghcr.io/astral-sh/uv:<version> AS uv`: {found}"
    assert len({match[1] for match in found.values()}) == 1, "the two Dockerfiles name different uv"
