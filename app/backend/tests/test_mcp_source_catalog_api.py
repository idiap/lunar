# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Aggregate browsing retains exact ownership and version-specific detail links."""

import asyncio
import hashlib
import json
import sys
from urllib.parse import urlparse, parse_qs

import asyncpg
import auth
from starlette.testclient import TestClient

from domain_packages.archive import validate_archive
from domain_packages.importer import import_validated
from domain_packages.storage import VersionStorage
from test_package_archive import write_zip
from test_mcp_connection_api import application, setup_owners, wait_for_sync, SERVER
from mcp_catalog_fixture import SKILL, SKILL_PATH
from mcp_connections import catalog_routes
from test_workflow_export import PRISM


def test_all_source_catalogs_search_and_exact_detail_binding(
    postgres_url, tmp_path, monkeypatch
):
    tokens = setup_owners(postgres_url, monkeypatch)
    storage = VersionStorage(tmp_path / "store")
    monkeypatch.setenv("LUNAR_PACKAGE_STORAGE_ROOT", str(storage.root))

    async def setup():
        connection = await asyncpg.connect(postgres_url)
        try:
            owner = await connection.fetchval(
                "SELECT id FROM users ORDER BY created_at LIMIT 1"
            )
            contexts = []
            for index in range(2):

                def mutate(manifest, payloads):
                    values = dict(payloads)
                    skill = json.loads(values["skills/stock.json"])
                    skill["name"] = "Stock summary " + str(index)
                    values["skills/stock.json"] = json.dumps(skill).encode()
                    annotation = {
                        "declaration": "inventory",
                        "id": "inventory",
                        "entry_argument": "request",
                        "prepare_hook": "prepare",
                        "input_schema": {"type": "object"},
                    }
                    values["repository/main.prism"] = (
                        "# lunar-runtime: " + json.dumps(annotation) + "\n"
                    ).encode() + PRISM
                    values["repository/prepare.py"] = (
                        b"def prepare(**values): return values\n"
                    )
                    manifest["runtime"]["entrypoints"] = [
                        {
                            "id": "prepare",
                            "operation": "prepare",
                            "file": "repository/prepare.py",
                            "callable": "prepare",
                        }
                    ]
                    manifest["collections"]["repository"][0]["files"] = [
                        "repository/main.prism",
                        "repository/prepare.py",
                    ]
                    manifest["files"] = [
                        {
                            "path": path,
                            "size": len(content),
                            "sha256": hashlib.sha256(content).hexdigest(),
                            "media_type": (
                                "text/plain"
                                if path.endswith(".prism")
                                else "application/json"
                            ),
                        }
                        for path, content in values.items()
                    ]
                    return manifest, list(values.items())

                path = tmp_path / (str(index) + ".zip")
                write_zip(path, mutate=mutate)
                archive = validate_archive(path, tmp_path / (str(index) + "-staged"))
                contexts.append(
                    await import_validated(
                        connection, storage, user_id=owner, archive=archive
                    )
                )
            return contexts
        finally:
            await connection.close()

    contexts = asyncio.run(setup())
    with TestClient(application()) as client:
        client.cookies.set(auth.SESSION_COOKIE, tokens[0])
        created = client.post(
            "/api/mcp-connections",
            json={
                "name": "Connected research",
                "adapter": "bioagents",
                "config": {
                    "transport": "stdio",
                    "command": sys.executable,
                    "args": [str(SERVER), "--catalog"],
                },
            },
        )
        assert created.status_code == 202
        url = "/api/mcp-connections/" + created.json()["id"]
        ready = wait_for_sync(client, url)
        assert ready["sync_state"] == "ready", ready
        sources = client.get("/api/package-sources").json()["sources"]
        assert len(sources) == 3
        skills = client.get("/api/package-sources/skills").json()
        assert skills["total"] == 3
        assert len(skills["groups"]) == 3
        for group in skills["groups"]:
            assert group["hierarchy"]["total"] == 1
            leaf = group["hierarchy"]["roles"][0]["themes"][0]["clusters"][0]["skills"][
                0
            ]
            source = group["source"]
            if source["kind"] == "package":
                detail_url = leaf["detail_url"]
                query = parse_qs(urlparse(detail_url).query)
                assert query["package_version_id"] == [source["version_id"]]
                response = client.get(
                    "/api" + detail_url,
                    headers={"X-Lunar-Package-Version": source["version_id"]},
                )
                assert response.status_code == 200
                assert response.json()["display_name"] == leaf["display_name"]
        assert client.get("/api/package-sources/skills?q=Analyze").json()["total"] == 1
        assert client.get("/api/package-sources/skills?q=Stock").json()["total"] == 2

        def no_full_inventory(*args, **kwargs):
            raise AssertionError("Workflow lists must not load full inventories")

        with monkeypatch.context() as patch:
            patch.setattr(catalog_routes, "revision", no_full_inventory)
            workflows = client.get("/api/package-sources/workflows").json()

        # Collapsed groups never derive package graphs or load connection inventories.
        with monkeypatch.context() as patch:
            patch.setattr(catalog_routes, "revision", no_full_inventory)
            patch.setattr(catalog_routes, "repository_bundle", no_full_inventory)
            summary = client.get("/api/package-sources/workflows?summary=1").json()
        assert [group["source"] for group in summary["groups"]] == sources
        assert all("workflows" not in group for group in summary["groups"])
        for group in workflows["groups"]:
            response = client.get(
                "/api/package-sources/workflows",
                params={"source_id": group["source"]["id"]},
            )
            assert response.status_code == 200
            assert response.json() == {
                "groups": [group],
                "total": len(group["workflows"]),
            }
        assert (
            client.get(
                "/api/package-sources/workflows?source_id=mcp:missing"
            ).status_code
            == 404
        )
        assert workflows["total"] == 3
        assert (
            len(
                {
                    item["id"]
                    for group in workflows["groups"]
                    for item in group["workflows"]
                }
            )
            == 3
        )
        # An ambient selection does not hide other owned source groups.
        assert (
            client.get(
                "/api/package-sources/skills",
                headers={"X-Lunar-Package-Version": str(contexts[1].version_id)},
            ).json()
            == skills
        )

        asset_url = (
            url + "/asset?revision_id=" + ready["revision_id"] + "&path=" + SKILL_PATH
        )
        payload = client.get(asset_url)
        assert payload.status_code == 200
        assert payload.content == SKILL.encode()
        assert payload.headers["x-content-type-options"] == "nosniff"
        assert payload.headers["content-disposition"].startswith("attachment;")
        assert client.get(url + "/asset?path=../../etc/passwd").status_code == 404
        client.cookies.set(auth.SESSION_COOKIE, tokens[1])
        assert client.get("/api/package-sources").json() == {"sources": []}
        assert client.get("/api/package-sources/skills").json() == {
            "groups": [],
            "total": 0,
        }
        assert client.get("/api/package-sources/workflows").json() == {
            "groups": [],
            "total": 0,
        }
        assert client.get("/api/package-sources/workflows?summary=1").json() == {
            "groups": []
        }
        assert (
            client.get(
                "/api/package-sources/workflows", params={"source_id": sources[0]["id"]}
            ).status_code
            == 404
        )
        assert client.get(asset_url).status_code == 404
