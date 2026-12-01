# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""A restored run may move only from its checkpoint's owned canonical path."""

from uuid import uuid4

import pytest

from scripts.installation_backup import relocated_run_root


def test_restore_rebases_owned_run_paths_and_rejects_foreign_or_untrusted_paths(
    tmp_path,
):
    identities = {key: uuid4() for key in ("user_id", "package_id", "version_id", "id")}
    source, target = tmp_path / "original", tmp_path / "new location's packages"
    path = source.joinpath(
        *(identities[key].hex for key in ("user_id", "package_id", "version_id")),
        "runs",
        identities["id"].hex,
    )
    row = {key: str(value) for key, value in identities.items()} | {
        "artifact_root": str(path)
    }
    restored = relocated_run_root(row, str(source), str(target))
    assert restored == str(target / path.relative_to(source))
    for invalid in (
        row | {"user_id": str(uuid4())},
        row | {"version_id": str(uuid4())},
        row | {"artifact_root": str(source / "unrelated")},
        row | {"artifact_root": str(source / ".." / "private")},
        row | {"id": "../private"},
    ):
        with pytest.raises(ValueError):
            relocated_run_root(invalid, str(source), str(target))
