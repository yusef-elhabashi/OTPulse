"""Regenerate the hash-pinned dependency locks in ``requirements/``.

Run with the project's virtual environment after editing ``pyproject.toml``:

    .venv\\Scripts\\python.exe scripts\\lock_dependencies.py [--upgrade]

``runtime.txt`` is resolved first and constrains the other two, so a package that
appears in several locks always has the same version.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCKS: dict[str, list[str]] = {
    "runtime.txt": [],
    "opcua.txt": ["opcua"],
    "dev.txt": ["dev", "media", "opcua"],
}


def main() -> int:
    upgrade = ["--upgrade"] if "--upgrade" in sys.argv[1:] else []
    env = {**os.environ, "CUSTOM_COMPILE_COMMAND": "python scripts/lock_dependencies.py"}
    for filename, extras in LOCKS.items():
        command = [
            sys.executable, "-m", "piptools", "compile", "pyproject.toml",
            "--output-file", f"requirements/{filename}",
            "--generate-hashes", "--strip-extras", "--allow-unsafe", "--quiet",
            *upgrade,
        ]  # fmt: skip
        for extra in extras:
            command += ["--extra", extra]
        if extras:
            command += ["--constraint", "requirements/runtime.txt"]
        print(f"Locking requirements/{filename}", flush=True)
        subprocess.run(command, cwd=ROOT, env=env, check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
