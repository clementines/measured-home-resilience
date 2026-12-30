from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import httpx

from .config import CACHE_DIR, HTTP_TIMEOUT, USER_AGENT

_client: httpx.Client | None = None


def client() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(
            timeout=httpx.Timeout(HTTP_TIMEOUT, read=300.0),
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
        )
    return _client


def get_json(url: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> Any:
    response = client().get(url, params=params, headers=headers)
    response.raise_for_status()
    return response.json()


def post_json(url: str, payload: dict[str, Any], headers: dict[str, str] | None = None) -> Any:
    response = client().post(url, json=payload, headers=headers)
    response.raise_for_status()
    return response.json()


def get_bytes(url: str, params: dict[str, Any] | None = None) -> bytes:
    response = client().get(url, params=params)
    response.raise_for_status()
    return response.content


def cache_path(kind: str, key: str, suffix: str) -> Path:
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
    folder = CACHE_DIR / kind
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{digest}{suffix}"


def read_json_cache(kind: str, key: str) -> Any | None:
    path = cache_path(kind, key, ".json")
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return None


def write_json_cache(kind: str, key: str, payload: Any) -> None:
    path = cache_path(kind, key, ".json")
    path.write_text(json.dumps(payload), encoding="utf-8")
