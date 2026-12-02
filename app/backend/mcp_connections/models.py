# SPDX-FileCopyrightText: Copyright © 2026 Idiap Research Institute <contact@idiap.ch>
#
# SPDX-FileContributor: Danilo Gusicuma <danilo.gusicuma@idiap.ch>
# Neuro-symbolic AI Group
#
# SPDX-License-Identifier: Apache-2.0
"""Public connection configuration; credentials are stored separately."""

from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StdioConfig(StrictModel):
    transport: Literal["stdio"] = "stdio"
    command: str = Field(min_length=1)
    args: list[str] = Field(default_factory=list)
    cwd: str | None = None
    timeout_seconds: int = Field(default=120, ge=1, le=600)
    execution_timeout_seconds: int = Field(default=3600, ge=1, le=86400)

    @field_validator("command", "cwd")
    @classmethod
    def valid_path(cls, value):
        if value is not None and (not value.strip() or "\0" in value):
            raise ValueError("A nonempty command or directory is required")
        return value

    @field_validator("args")
    @classmethod
    def valid_arguments(cls, values):
        if any("\0" in value for value in values):
            raise ValueError("Arguments cannot contain null bytes")
        return values


class HttpConfig(StrictModel):
    transport: Literal["streamable-http"] = "streamable-http"
    url: str
    timeout_seconds: int = Field(default=120, ge=1, le=600)
    execution_timeout_seconds: int = Field(default=3600, ge=1, le=86400)

    @field_validator("url")
    @classmethod
    def valid_url(cls, value):
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
            or parsed.query
        ):
            raise ValueError(
                "Use an HTTP endpoint without credentials, query, or fragment"
            )
        return value


TransportConfig = Annotated[StdioConfig | HttpConfig, Field(discriminator="transport")]


class ConnectionCreate(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    adapter: Literal[
        "skills", "mathformer", "bioagents", "abducer", "ruler", "causal-agents", "mechformer"
    ] = "skills"
    config: TransportConfig
    # Environment overrides for stdio; request headers for HTTP. Always encrypted.
    credentials: dict[str, str] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def valid_name(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("A connection name is required")
        return value

    @field_validator("credentials")
    @classmethod
    def valid_credentials(cls, value):
        if any(
            not key or any(c in key + item for c in "\0\r\n")
            for key, item in value.items()
        ):
            raise ValueError("Invalid credential key or value")
        return value


def source_id(kind: Literal["package", "mcp"], identity) -> str:
    return f"{kind}:{identity}"


def item_id(source: str, native_id: str) -> str:
    """Length-prefixed source prevents ambiguity without rewriting native IDs."""
    return f"{len(source)}:{source}:{native_id}"
