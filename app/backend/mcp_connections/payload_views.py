# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Deterministic JSON field views used by checked PRISM branch routers."""

from .repository import canonical_json


def view_values(projections, type_name, value, *, present=True):
    result = {}
    for field, path in projections.get(type_name, {}).items():
        selected = value
        if present:
            for part in path:
                if not isinstance(selected, dict) or part not in selected:
                    raise ValueError("A declared payload view is unavailable")
                selected = selected[part]
        result[field] = canonical_json(selected) if present else "null"
    return result
