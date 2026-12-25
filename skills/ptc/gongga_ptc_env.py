"""Prepare the per-home PTC environment before a kernel starts.

The selected environment is an immutable generation. A changed skill project creates a
sibling generation and moves the selection only after installation succeeds, so a running
kernel never loses the files it is using.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

#: The uv to run: the harness names the one it resolved, so a machine that has uv only
#: where the harness put it uses that copy rather than whatever its own PATH holds.
UV = os.environ.get("GONGGA_UV") or "uv"


def run(arguments):
    """Run uv without capturing its diagnostics into the protocol stream."""
    return subprocess.run(arguments, stdout=subprocess.PIPE, check=False).returncode


def skill_roots(skills):
    """The harness and machine skill directories, without duplicating a root."""
    roots = [skills]
    private = os.environ.get("GONGGA_AGENTS_HOME")
    machine = Path(private) / "skills" if private else Path.home() / ".agents/skills"
    if machine not in roots:
        roots.append(machine)
    return roots


def project_skills(project, skills):
    """The package skills and the bytes that can change their installed dependencies."""
    project = project.resolve()
    records = [(project, "")]
    seen = {project}
    for root in skill_roots(skills):
        if not root.is_dir():
            continue
        for directory in sorted(root.iterdir()):
            if not directory.is_dir() or directory.resolve() in seen:
                continue
            seen.add(directory.resolve())
            markers = [directory / name for name in ("pyproject.toml", "uv.lock")]
            markers = [path for path in markers if path.is_file()]
            if not markers:
                continue
            digest = hashlib.sha256()
            digest.update(str(sys.version_info[:2]).encode("utf-8"))
            for path in markers:
                digest.update(path.name.encode("utf-8"))
                digest.update(path.read_bytes())
            records.append((directory, digest.hexdigest()))
    digest = hashlib.sha256()
    for name in ("pyproject.toml", "uv.lock"):
        path = project / name
        if path.is_file():
            digest.update(name.encode("utf-8"))
            digest.update(path.read_bytes())
    records[0] = (project, digest.hexdigest())
    return records


def python(environment):
    """The interpreter inside a generation on this platform."""
    return environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def install(environment, projects):
    """Install the base and then the union of the other skill projects."""
    interpreter = str(python(environment))
    if run([UV, "venv", str(environment)]) != 0:
        raise RuntimeError(f"uv could not create {environment}")
    if run([UV, "pip", "install", "--python", interpreter, "-e", str(projects[0][0])]) != 0:
        raise RuntimeError(f"uv could not install the PTC project {projects[0][0]}")
    others = projects[1:]
    if not others:
        return {}
    command = [UV, "pip", "install", "--python", interpreter]
    for directory, _digest in others:
        command.extend(["-e", str(directory)])
    if run(command) == 0:
        return {}
    # One resolver sees the union: a conflict is reported for every project in that
    # failed union rather than silently resolving a different subset.
    failures = {directory.name: "the combined skill dependency resolution failed" for directory, _ in others}
    print(json.dumps(failures, sort_keys=True), file=sys.stderr)
    return failures


def prepare(project, skills):
    """Select the current generation, creating it beside the home when it changed."""
    home = Path(os.environ.get("GONGGA_HOME", str(project.parent.parent))).resolve()
    records = project_skills(project, skills)
    fingerprint = hashlib.sha256(
        json.dumps([[str(path), digest] for path, digest in records], sort_keys=True).encode("utf-8")
    ).hexdigest()
    generations = home / ".ptc-venvs"
    generations.mkdir(parents=True, exist_ok=True)
    selection = home / ".ptc-environment.json"
    if selection.is_file():
        try:
            saved = json.loads(selection.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        environment = Path(saved.get("environment", ""))
        if saved.get("fingerprint") == fingerprint and python(environment).is_file():
            return environment
    # A generation already built for this fingerprint is the same environment, so a
    # second session that flips the shared selection back reuses it instead of building
    # another copy beside it.
    environment = next(
        (candidate for candidate in sorted(generations.glob(f"{fingerprint}-*")) if python(candidate).is_file()),
        None,
    )
    if environment is None:
        environment = generations / f"{fingerprint}-{uuid.uuid4().hex}"
        failures = install(environment, records)
        unavailable = environment / "gongga-ptc-unavailable.json"
        unavailable.write_text(json.dumps(failures, sort_keys=True), encoding="utf-8")
    temporary = selection.with_name(f".{selection.name}.{os.getpid()}")
    temporary.write_text(
        json.dumps({"fingerprint": fingerprint, "environment": str(environment)}, sort_keys=True),
        encoding="utf-8",
    )
    os.replace(temporary, selection)
    (home / ".ptc-environment").write_text(str(environment) + "\n", encoding="utf-8")
    return environment


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--skills", type=Path, required=True)
    arguments = parser.parse_args()
    try:
        environment = prepare(arguments.project.resolve(), arguments.skills.resolve())
    except (OSError, RuntimeError) as error:
        print(f"PTC environment: {error}", file=sys.stderr)
        return 1
    print(environment)
    return 0


if __name__ == "__main__":
    sys.exit(main())
