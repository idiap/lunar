# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Create first-run local settings without replacing an existing configuration."""

import base64
import os
from pathlib import Path
import secrets


def configure_local_env(root: Path) -> bool:
    root = root.resolve()
    config = root / "app/.env"
    if config.exists():
        return False

    password = secrets.token_hex(24)
    storage = root / "var/packages"
    replacements = {
        "LUNAR_PACKAGE_STORAGE_ROOT": str(storage),
        "POSTGRES_PASSWORD": password,
        "DATABASE_URL": f"postgresql://reports:{password}@db:5432/reports",
        "AUTH_SECRET": secrets.token_hex(32),
        "ENCRYPTION_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        "BYPASS_VERIFICATION": "true",
    }
    lines = []
    for line in (root / "app/.env.example").read_text().splitlines():
        key = line.split("=", 1)[0]
        lines.append(f"{key}={replacements[key]}" if key in replacements else line)
    storage.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(descriptor, "w") as output:
        output.write("\n".join(lines) + "\n")
    print(f"Created {config} and {storage}")
    print(
        "Local accounts skip email verification. Edit app/.env for shared deployments."
    )
    return True


if __name__ == "__main__":
    configure_local_env(Path(__file__).resolve().parents[1])
