import os
from pathlib import Path
import shutil
import subprocess

import pytest
import yaml


_ROOT = Path(__file__).resolve().parents[2]


_SECURITY_FIELDS = {
    "JWT_SECRET",
    "ADMIN_TOKEN",
    "SIMULATOR_SESSION_SECRET",
    "SIMULATOR_CSRF_ORIGIN_ALLOWLIST",
}


def _read_compose(name: str) -> dict:
    return yaml.safe_load((_ROOT / name).read_text(encoding="utf-8"))


def _read_text(name: str) -> str:
    return (_ROOT / name).read_text(encoding="utf-8")


def test_base_compose_is_production_like_and_fails_closed() -> None:
    services = _read_compose("docker-compose.yml")["services"]
    environment = services["app"]["environment"]

    assert environment["ENV"] == "${ENV:-prod}"
    assert "ENVIRONMENT" not in environment
    for field in ("ADMIN_TOKEN", "JWT_SECRET"):
        assert environment[field] == f"${{{field}:-}}"
    assert "SIMULATOR_SESSION_SECRET" not in environment
    assert "SIMULATOR_CSRF_ORIGIN_ALLOWLIST" not in environment
    for name in ("app", "redis", "db"):
        assert all(port.startswith("127.0.0.1:") for port in services[name]["ports"])
    assert not any("seeds" in mount for mount in services["app"]["volumes"])


def test_dev_compose_uses_canonical_env_and_explicit_dev_defaults() -> None:
    environment = _read_compose("docker-compose.dev.yml")["services"]["app"][
        "environment"
    ]

    assert environment["ENV"] == "dev"
    assert "ENVIRONMENT" not in environment
    assert "change-me" in environment["JWT_SECRET"]
    assert "change-me" in environment["ADMIN_TOKEN"]
    assert "change-me" in environment["SIMULATOR_SESSION_SECRET"]
    assert environment["SIMULATOR_CSRF_ORIGIN_ALLOWLIST"].endswith(":-}")


def test_dockerfiles_have_distinct_documented_roles() -> None:
    base = _read_compose("docker-compose.yml")["services"]["app"]["build"]
    dev = _read_compose("docker-compose.dev.yml")["services"]["app"]["build"]
    canonical_dockerfile = (_ROOT / "docker" / "Dockerfile").read_text(
        encoding="utf-8"
    )
    dev_dockerfile = (_ROOT / "Dockerfile").read_text(encoding="utf-8")

    assert base["dockerfile"] == "docker/Dockerfile"
    assert dev["dockerfile"] == "Dockerfile"
    assert "canonical base/production image" in canonical_dockerfile
    assert "development image" in dev_dockerfile
    assert base["target"] == "core"
    tools = _read_compose("docker-compose.yml")["services"]["tools"]
    assert tools["build"] == {**base, "target": "tools"}
    assert tools["profiles"] == ["maintenance"]
    assert "ENTRYPOINT" not in canonical_dockerfile
    assert 'CMD ["alembic", "-c", "migrations/alembic.ini", "upgrade", "head"]' in canonical_dockerfile
    assert 'ENTRYPOINT ["./docker/docker-entrypoint.sh"]' in dev_dockerfile
    assert 'CMD ["uvicorn", "app.hub_app:app"' in canonical_dockerfile
    assert 'CMD ["uvicorn", "app.main:app"' in dev_dockerfile


def test_both_images_consume_readiness_health() -> None:
    canonical_dockerfile = _read_text("docker/Dockerfile")
    dev_dockerfile = _read_text("Dockerfile")

    for dockerfile in (canonical_dockerfile, dev_dockerfile):
        assert "HEALTHCHECK" in dockerfile
        assert "http://127.0.0.1:8000/health" in dockerfile
    assert "urllib.request.urlopen" in canonical_dockerfile


def test_dev_image_content_gate_excludes_runtime_and_dependency_trees() -> None:
    dockerignore = {
        line.strip()
        for line in _read_text(".dockerignore").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    assert {
        ".local-run",
        ".venv",
        "node_modules",
        "**/node_modules",
        "*.db",
        "**/*.db",
    } <= dockerignore

    workflow = yaml.safe_load(_read_text(".github/workflows/quality.yml"))
    job = workflow["jobs"]["dev-image-content"]
    assert "if" not in job, "Dev image content must be checked on every workflow trigger"

    commands = "\n".join(
        str(step.get("run", "")) for step in job["steps"] if isinstance(step, dict)
    )
    assert "docker build --file Dockerfile --target runtime" in commands
    for sentinel in (
        ".local-run/t502-sentinel.db",
        ".venv/t502-sentinel",
        "node_modules/t502-sentinel",
        "admin-ui/node_modules/t502-sentinel",
        "t502-root-sentinel.db",
    ):
        assert sentinel in commands
    assert "find /app -type d -name node_modules" in commands
    assert 'find /app -type f -name "*.db"' in commands


def test_dev_image_runs_shared_migrations_before_its_reload_command() -> None:
    dev_service = _read_compose("docker-compose.dev.yml")["services"]["app"]
    entrypoint = (_ROOT / "docker" / "docker-entrypoint.sh").read_text(
        encoding="utf-8"
    )

    assert dev_service["build"]["dockerfile"] == "Dockerfile"
    assert dev_service["command"][:3] == ["uvicorn", "app.main:app", "--host"]
    assert "alembic -c migrations/alembic.ini upgrade head" in entrypoint
    assert entrypoint.index("alembic -c migrations/alembic.ini upgrade head") < entrypoint.index(
        'exec "$@"'
    )
    assert "exec uvicorn" not in entrypoint


@pytest.mark.skipif(
    os.name == "nt" or shutil.which("bash") is None,
    reason="entrypoint behavior test requires a POSIX shell",
)
def test_entrypoint_preserves_custom_command_after_migrations(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    trace = tmp_path / "trace.log"
    stubs = {
        # `python` is stubbed although the entrypoint no longer calls it: if a preflight ever
        # comes back to this file, the trace below shows it instead of passing silently.
        "python": "#!/bin/sh\ncat >/dev/null\nprintf 'preflight\\n' >> \"$TRACE\"\n",
        "alembic": "#!/bin/sh\nprintf 'alembic:%s\\n' \"$*\" >> \"$TRACE\"\n",
        "custom-command": (
            "#!/bin/sh\n"
            "printf 'command:%s|%s\\n' \"$1\" \"$2\" >> \"$TRACE\"\n"
        ),
    }
    for name, contents in stubs.items():
        executable = bin_dir / name
        executable.write_text(contents, encoding="utf-8", newline="\n")
        executable.chmod(0o755)

    environment = {
        **os.environ,
        "DATABASE_URL": "postgresql+asyncpg://unused:unused@db/unused",
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "TRACE": str(trace),
    }
    subprocess.run(
        [
            "bash",
            str(_ROOT / "docker" / "docker-entrypoint.sh"),
            "custom-command",
            "alpha",
            "two words",
        ],
        cwd=_ROOT,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
    )

    # The `alembic_version` preflight moved into `migrations/env.py` under T1701 (2026-09-21), so the
    # entrypoint runs the migrations and nothing before them. What this test is for is unchanged: the
    # migrations run BEFORE the image's own command, and the command survives with its arguments
    # intact. That the preflight still happens is held by
    # `tooling-tests/portable/test_p017_t1701_the_alembic_version_bootstrap_has_one_owner.py` and measured by the
    # provisioning tests, which build a database from empty through this same entry.
    assert trace.read_text(encoding="utf-8").splitlines() == [
        "alembic:-c migrations/alembic.ini upgrade head",
        "command:alpha|two words",
    ]


def test_env_example_has_no_runnable_non_dev_security_placeholders() -> None:
    values = {}
    for raw_line in (_ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key] = value

    assert values["ENV"] == "prod"
    for field in _SECURITY_FIELDS:
        assert values[field] == ""


def test_active_local_callers_select_dev_configuration_explicitly() -> None:
    """Source-policy guard on the local launcher; runtime Compose behavior is verified separately.

    Documentation is outside the checks (owner's decision 2026-10-16, programme 041 `T4102`): this
    test reads no Markdown.
    """
    real_simulator_runner = _read_text("scripts/run_real_simulator.ps1")

    assert (
        "$script:DevComposeFiles = @('-f', 'docker-compose.yml', "
        "'-f', 'docker-compose.dev.yml')"
    ) in real_simulator_runner
    assert (
        "$argsWithAnsi = @('--ansi','never') + $script:DevComposeFiles + $composeArgs"
    ) in real_simulator_runner


# 2026-09-28, programme 023 slice (d), decision R1: the periodic clearing loop is OFF unless a deployment turns it
# on, and the hub's deployment entrypoint can. The base Compose file passes the variable with the safe default
# (`false`), so a separate hub sets `CLEARING_PERIODIC_ENABLED=true` in its environment; the dev override (a
# simulator stand) never turns it on. `ENV` never implies it (a production simulator demo is still `ENV=prod`).
def test_the_hub_entrypoint_passes_the_periodic_clearing_switch_with_a_false_default() -> None:
    from tests.p023_support import require_target

    base = _read_compose("docker-compose.yml")["services"]["app"]["environment"]
    dev = _read_compose("docker-compose.dev.yml")["services"]["app"]["environment"]

    require_target(
        base.get("CLEARING_PERIODIC_ENABLED") == "${CLEARING_PERIODIC_ENABLED:-false}",
        f"docker-compose.yml passes CLEARING_PERIODIC_ENABLED={base.get('CLEARING_PERIODIC_ENABLED')!r}",
    )
    assert "CLEARING_PERIODIC_ENABLED" not in dev, "the dev (simulator) stand must not enable periodic clearing"
