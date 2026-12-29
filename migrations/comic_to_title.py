# /// script
# requires-python = ">=3.10"
# dependencies = ["requests"]
# ///

import json
import os
import sys

import requests


API_URL = os.environ.get("HYDRUS_API_URL", "http://127.0.0.1:45869").rstrip("/")
API_KEY = os.environ.get("HYDRUS_API_KEY", "")
TEST_RUN = os.environ.get("TEST_RUN", "").strip().lower() in {"1", "true", "yes", "on"}

SOURCE_NAMESPACE = "comic:"
TARGET_NAMESPACE = "title:"
TAG_SERVICE = "comic"
TAG_SERVICE_KEY = os.environ.get("HYDRUS_TAG_SERVICE_KEY", "").strip()


def api_get(session: requests.Session, endpoint: str, params: dict | None = None) -> dict:
    response = session.get(f"{API_URL}/{endpoint}", params=params, timeout=60)
    response.raise_for_status()
    return response.json()


def api_post(session: requests.Session, endpoint: str, payload: dict) -> None:
    response = session.post(f"{API_URL}/{endpoint}", json=payload, timeout=60)
    response.raise_for_status()


def extract_comic_tags(metadata: dict) -> dict[str, list[str]]:
    """comic:* tags per service that currently holds them (legacy files may
    store them in the public repository instead of the comic service)."""
    result: dict[str, list[str]] = {}
    for service_key, service in metadata.get("tags", {}).items():
        storage_tags = service.get("storage_tags", {})
        found = sorted({
            tag
            for status in ("0", "2")
            for tag in storage_tags.get(status, [])
            if tag.startswith(SOURCE_NAMESPACE)
        })
        if found:
            result[service_key] = found
    return result


def main() -> int:
    if not API_KEY:
        print("HYDRUS_API_KEY is required.", file=sys.stderr)
        return 2

    session = requests.Session()
    session.headers["Hydrus-Client-API-Access-Key"] = API_KEY
    catalog = api_get(session, "get_services")
    service_types = {
        key: service.get("type")
        for key, service in catalog.get("services", {}).items()
    }

    search = api_get(
        session,
        "get_files/search_files",
        {"tags": json.dumps([f"{SOURCE_NAMESPACE}*"])},
    )
    file_ids = search["file_ids"]
    if not file_ids:
        print("No comic:* tags found.")
        return 0

    changes: dict[int, dict[str, tuple[list[str], list[str]]]] = {}
    batch_size = 100
    for start in range(0, len(file_ids), batch_size):
        batch = file_ids[start : start + batch_size]
        result = api_get(
            session,
            "get_files/file_metadata",
            {"file_ids": json.dumps(batch)},
        )
        for metadata in result["metadata"]:
            per_service = extract_comic_tags(metadata)
            if per_service:
                changes[metadata["file_id"]] = {
                    service_key: (
                        [
                            TARGET_NAMESPACE + tag[len(SOURCE_NAMESPACE):]
                            for tag in tags
                        ],
                        tags,
                    )
                    for service_key, tags in per_service.items()
                }

    print(
        f"{'Would migrate' if TEST_RUN else 'Migrating'} "
        f"{len(changes)} files from comic:* to title:* "
        f"({'TEST_RUN' if TEST_RUN else 'LIVE'}). "
        f"({sum(len(v) for v in changes.values())} file/service pairs.)"
    )
    for file_id, per_service in changes.items():
        for service_key, (additions, removals) in per_service.items():
            for source, target in zip(removals, additions):
                print(f"  {file_id} [{service_key[:8]}]: {source} -> {target}")
        if TEST_RUN:
            continue
        actions: dict[str, dict[str, list[str]]] = {}
        for service_key, (additions, removals) in per_service.items():
            service_type = service_types.get(service_key)
            if service_type == 5:
                add_action, remove_action = "0", "1"
            elif service_type == 0:
                add_action, remove_action = "2", "4"
            else:
                continue  # aggregate/view domain: mirrors storage, not writable
            actions[service_key] = {add_action: additions, remove_action: removals}
        if actions:
            api_post(
                session,
                "add_tags/add_tags",
                {
                    "file_ids": [file_id],
                    "service_keys_to_actions_to_tags": actions,
                },
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
