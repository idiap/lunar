# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Bundle a frozen workflow's payload schemas for an offline browser form."""

from copy import deepcopy
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote, unquote, urldefrag, urlsplit

from .contracts import asset_bytes, asset_path
from .workflow_contract.validator import Semantics


def input_schema(workflow, assets):
    if workflow.get("format") == "prism-workflow/v1":
        return deepcopy(workflow["runtime_binding"]["input_schema"])
    with TemporaryDirectory(prefix="lunar-mcp-input-") as temporary:
        root = Path(temporary).resolve()
        for asset in assets:
            target = root / str(asset_path(asset["path"]))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(asset_bytes(asset))
        descriptor = root / str(asset_path(workflow["source_path"]))
        try:
            semantics = Semantics(workflow["contract"], descriptor.parent, root)
            return bundle(workflow["contract"], semantics, root)
        except (OSError, KeyError, ValueError, LookupError):
            raise ValueError(
                "The source input schemas could not be bundled for this revision"
            ) from None


def bundle(document, semantics, root):
    resources = semantics.schemas.resources
    names = {
        uri: "schema_"
        + hashlib.sha256(
            Path(unquote(urlsplit(uri).path)).relative_to(root).as_posix().encode()
        ).hexdigest()[:24]
        for uri in resources
    }
    pointers = {}

    def index(value, path, locations):
        if isinstance(value, dict):
            locations[id(value)] = path
            for key, item in value.items():
                index(
                    item,
                    path + "/" + str(key).replace("~", "~0").replace("/", "~1"),
                    locations,
                )
        elif isinstance(value, list):
            for key, item in enumerate(value):
                index(item, path + "/" + str(key), locations)

    for uri, resource in resources.items():
        pointers[uri] = {}
        index(resource, "", pointers[uri])

    def reference(value):
        uri, fragment = urldefrag(value)
        if uri not in names:
            raise ValueError("Unreceived schema resource")
        pointer = unquote(fragment)
        if pointer and not pointer.startswith("/"):
            target = semantics.schemas.registry.resolver().lookup(value).contents
            pointer = pointers[uri][id(target)]
        return "#/$defs/" + names[uri] + quote(pointer, safe="/~")

    def literal(value):
        if isinstance(value, str) and value.startswith(root.as_uri()):
            raise ValueError("Runtime-local reference in a schema literal")
        if isinstance(value, dict):
            return {key: literal(item) for key, item in value.items()}
        if isinstance(value, list):
            return [literal(item) for item in value]
        return deepcopy(value)

    def rewrite(value):
        if not isinstance(value, dict):
            return value
        result = {}
        for key, item in value.items():
            if key in {"$id", "$anchor"}:
                continue
            if key == "$ref":
                result[key] = reference(item)
            elif key in {
                "properties",
                "patternProperties",
                "$defs",
                "definitions",
                "dependentSchemas",
            }:
                result[key] = {name: rewrite(child) for name, child in item.items()}
            elif key in {"allOf", "anyOf", "oneOf", "prefixItems"}:
                result[key] = [rewrite(child) for child in item]
            elif key in {
                "items",
                "additionalProperties",
                "unevaluatedProperties",
                "unevaluatedItems",
                "propertyNames",
                "contains",
                "not",
                "if",
                "then",
                "else",
                "contentSchema",
            }:
                result[key] = rewrite(item)
            else:
                result[key] = literal(item)
        return result

    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": {},
        "required": [],
        "additionalProperties": False,
        "$defs": {
            name: rewrite(resources[uri])
            for uri, name in sorted(names.items(), key=lambda item: item[1])
        },
    }
    for name, port in document["inputs"].items():
        definition = rewrite(semantics.types[port["type"]])
        schema["properties"][name] = definition
        if port.get("required", True):
            schema["required"].append(name)
    return schema
