import json
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def dry_run(*args):
    command = "& ./install.ps1 -DryRun " + " ".join(args) + " | ConvertTo-Json -Compress"
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        cwd=ROOT, capture_output=True, text=True,
    )


def test_explicit_python_is_used_in_dry_run():
    result = dry_run("-Python", "'" + sys.executable.replace("'", "''") + "'")
    assert result.returncode == 0, result.stderr
    assert Path(json.loads(result.stdout)["Python"]).resolve() == Path(sys.executable).resolve()


def test_missing_explicit_python_is_rejected():
    result = dry_run("-Python", "'C:\\nonexistent-ink14\\python.exe'")
    assert result.returncode != 0


def test_automatically_finds_python_313():
    result = dry_run()
    assert result.returncode == 0, result.stderr
    python = json.loads(result.stdout)["Python"]
    version = subprocess.check_output(
        [python, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"], text=True
    ).strip()
    assert version == "3.13"


def test_temporary_instance_uses_separate_resources():
    instance = uuid4().hex
    result = dry_run("-TestInstance", instance)
    assert result.returncode == 0, result.stderr
    isolated = json.loads(result.stdout)
    normal = json.loads(dry_run().stdout)
    for key in ("App", "Data", "Start", "Task"):
        assert isolated[key] != normal[key]
        assert instance in isolated[key]
    assert not Path(isolated["App"]).parent.exists()
    assert normal["Task"] == "INK14-Maintenance"


def test_temporary_instance_rejects_invalid_name():
    result = dry_run("-TestInstance", "'../escape'")
    assert result.returncode != 0
