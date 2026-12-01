# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Validate source assets without reading paths outside the received snapshot."""

import base64
import binascii
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
from tempfile import TemporaryDirectory
from urllib.parse import unquote

import yaml

from .workflow_contract.validator import (
    StrictLoader,
    DescriptorError,
    Semantics,
    validate,
)
from .client import MCPConnectionError


class CatalogError(MCPConnectionError):
    """A deterministic source-content error, safe to display in sync diagnostics."""


def asset_path(value):
    if not isinstance(value, str) or not value:
        raise CatalogError("An asset path is required")
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or any(part in {".", ".."} for part in path.parts)
        or any(char in value for char in ("\\", "\0", ":"))
        or path.as_posix() != value
        or unquote(value) != value
    ):
        raise CatalogError("Asset paths must be normalized source-relative paths")
    return path


def strict_yaml(text):
    try:
        for token in yaml.scan(text):
            if isinstance(
                token,
                (yaml.tokens.AliasToken, yaml.tokens.AnchorToken, yaml.tokens.TagToken),
            ):
                raise CatalogError(
                    "YAML aliases, anchors, and explicit tags are unsupported"
                )
        data = yaml.load(text, Loader=StrictLoader)
        json.dumps(data, allow_nan=False)
        return data
    except (yaml.YAMLError, DescriptorError, TypeError, ValueError) as error:
        raise CatalogError(str(error)) from None


def asset_bytes(asset):
    asset_path(asset.get("path"))
    content = asset.get("content")
    if not isinstance(content, str):
        raise CatalogError("Asset content must be text or base64")
    encoding = asset.get("encoding", "text")
    if encoding == "text":
        payload = content.encode("utf-8")
    elif encoding == "base64":
        try:
            payload = base64.b64decode(content, validate=True)
        except (ValueError, binascii.Error):
            raise CatalogError("Asset content is invalid base64") from None
    else:
        raise CatalogError("Unsupported asset encoding")
    if asset.get("sha256") != hashlib.sha256(payload).hexdigest():
        raise CatalogError("Asset digest mismatch: " + asset["path"])
    return payload


def skill_document(path, payload):
    path = asset_path(path)
    if path.name != "SKILL.md":
        raise CatalogError("Skill instructions must be in SKILL.md")
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError:
        raise CatalogError("SKILL.md must use UTF-8") from None
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        raise CatalogError("SKILL.md requires YAML frontmatter")
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise CatalogError("SKILL.md frontmatter is not closed")
    metadata = strict_yaml("".join(lines[1:end]))
    if not isinstance(metadata, dict):
        raise CatalogError("Skill frontmatter must be a mapping")
    name, description = metadata.get("name"), metadata.get("description")
    if (
        not isinstance(name, str)
        or not 1 <= len(name) <= 64
        or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name)
        or path.parent.name != name
    ):
        raise CatalogError(
            "Skill name must match its directory and the Agent Skills naming rules"
        )
    if (
        not isinstance(description, str)
        or not description.strip()
        or len(description) > 1024
    ):
        raise CatalogError("Skill description must contain 1–1024 characters")
    extra = metadata.get("metadata", {})
    if not isinstance(extra, dict) or any(
        not isinstance(v, str) for v in extra.values()
    ):
        raise CatalogError("Skill metadata must map strings to strings")
    for field in ("license", "compatibility", "allowed-tools"):
        if field in metadata and not isinstance(metadata[field], str):
            raise CatalogError("Skill " + field + " must be text")
    if len(metadata.get("compatibility", "")) > 500:
        raise CatalogError("Skill compatibility exceeds 500 characters")
    return {
        "native_id": str(path.parent),
        "name": name,
        "description": description,
        "instructions": "".join(lines[end + 1 :]),
        "frontmatter": metadata,
        "source_path": str(path),
    }


def condition_field_types(document, semantics):
    """Freeze only field types guaranteed by the received payload schemas."""
    paths = {()}

    def collect(value):
        if isinstance(value, dict):
            if "literal" in value:
                return
            reference = value.get("ref")
            if isinstance(reference, str):
                parts = reference.split(".")
                paths.update(tuple(parts[index:]) for index in range(len(parts)))
            for child in value.values():
                collect(child)
        elif isinstance(value, list):
            for child in value:
                collect(child)

    collect(document["flow"])
    result = {}
    for name, definition in semantics.types.items():
        fields = {}
        for path in sorted(paths):
            schema = definition
            try:
                for part in path:
                    schema = semantics.schemas.expand(schema)
                    if (
                        not isinstance(schema, dict)
                        or schema.get("type") != "object"
                        or part not in schema.get("required", [])
                        or part not in schema.get("properties", {})
                    ):
                        break
                    schema = schema["properties"][part]
                else:
                    schema = semantics.schemas.expand(schema)
                    if isinstance(schema, dict) and "type" in schema:
                        fields[".".join(path)] = schema["type"]
            except DescriptorError:
                continue
        if fields:
            result[name] = fields
    return result


def workflow_documents(paths, assets):
    """Apply the supplied structural, dataflow, effect, and provenance checks.

    Only bytes received through MCP are materialized. The upstream helper never
    imports a binding or retrieves a remote schema. A successful result asserts
    validation only, not source equivalence or runtime availability.
    """
    payloads = {}
    for asset in assets:
        path = str(asset_path(asset.get("path")))
        if path in payloads:
            raise CatalogError("Duplicate asset path: " + path)
        payloads[path] = asset_bytes(asset)
    documents = []
    identities = set()
    aliases = {}
    with TemporaryDirectory(prefix="lunar-mcp-contract-") as temporary:
        root = Path(temporary).resolve()
        for path, payload in payloads.items():
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)
        for path in paths:
            path = str(asset_path(path))
            if path not in payloads:
                raise CatalogError("Workflow descriptor is missing: " + path)
            try:
                data = strict_yaml(payloads[path].decode("utf-8"))
            except UnicodeDecodeError:
                raise CatalogError(
                    "Workflow descriptor must use UTF-8: " + path
                ) from None
            result = validate(root / path, repository_root=root)
            if not result["valid"]:
                errors = [
                    str(error).replace(str(root), "[source]")
                    for error in result["errors"]
                ]
                raise CatalogError(path + ": " + "; ".join(errors))
            identity = tuple(data[key] for key in ("namespace", "id", "version"))
            if identity in identities:
                raise CatalogError("Duplicate workflow identity: " + "/".join(identity))
            identities.add(identity)
            for alias in [data["id"], *data.get("aliases", [])]:
                key = (data["namespace"], data["version"], alias)
                if key in aliases and aliases[key] != identity:
                    raise CatalogError("Ambiguous workflow alias: " + alias)
                aliases[key] = identity
            from .prism_source import load_prism_source

            try:
                source = load_prism_source(data, payloads)
            except (ValueError, KeyError, AttributeError, TypeError) as exc:
                raise CatalogError("Invalid PRISM source: " + str(exc)) from exc
            documents.append(
                {
                    **({"native_prism": source} if source else {}),
                    "source_path": path,
                    "contract": data,
                    "condition_field_types": condition_field_types(
                        data, Semantics(data, (root / path).parent, root)
                    ),
                    "validation": {
                        "valid": True,
                        "runtime_bindings_verified": False,
                        "source_semantics_verified": False,
                    },
                }
            )
    return documents
