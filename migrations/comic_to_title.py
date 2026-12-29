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


def resolve_tag_service(session: requests.Session) -> tuple[str, str, str]:
    catalog = api_get(session, "get_services")
    services = catalog.get("services", catalog)
    matches = [
        service
        for group in services.values()
        if isinstance(group, list)
        for service in group
        if (
            service["service_key"].lower() == TAG_SERVICE_KEY.lower()
            if TAG_SERVICE_KEY
            else service["name"].lower() == TAG_SERVICE
        )
    ]
    if len(matches) != 1:
        raise ValueError("Expected exactly one matching comic tag service in /get_services.")
    service = matches[0]
    service_type = service["type"]
    if service_type == 5:
        return service["service_key"], "0", "1"
    if service_type == 0:
        return service["service_key"], "2", "4"
    raise ValueError(f"Unsupported comic tag service type: {service_type}")


def extract_comic_tags(metadata: dict, service_key: str) -> list[str]:
    storage_tags = metadata["tags"].get(service_key, {}).get("storage_tags", {})
    return sorted({
        tag
        for status in ("0", "2")
        for tag in storage_tags.get(status, [])
        if tag.startswith(SOURCE_NAMESPACE)
    })


def main() -> int:
    if not API_KEY:
        print("HYDRUS_API_KEY is required.", file=sys.stderr)
        return 2

    session = requests.Session()
    session.headers["Hydrus-Client-API-Access-Key"] = API_KEY
    service_key, add_action, remove_action = resolve_tag_service(session)

    search = api_get(
        session,
        "get_files/search_files",
        {"tags": json.dumps([f"{SOURCE_NAMESPACE}*"])},
    )
    file_ids = search["file_ids"]
    if not file_ids:
        print("No comic:* tags found.")
        return 0

    changes: dict[int, tuple[list[str], list[str]]] = {}
    batch_size = 100
    for start in range(0, len(file_ids), batch_size):
        batch = file_ids[start : start + batch_size]
        result = api_get(
            session,
            "get_files/file_metadata",
            {"file_ids": json.dumps(batch)},
        )
        for metadata in result["metadata"]:
            source_tags = extract_comic_tags(metadata, service_key)
            if source_tags:
                removals = source_tags
                additions = [TARGET_NAMESPACE + tag[len(SOURCE_NAMESPACE) :] for tag in source_tags]
                changes[metadata["file_id"]] = (additions, removals)

    print(
        f"{'Would migrate' if TEST_RUN else 'Migrating'} "
        f"{len(changes)} files from comic:* to title:* "
        f"({'TEST_RUN' if TEST_RUN else 'LIVE'})."
    )
    for file_id, (additions, removals) in changes.items():
        for source, target in zip(removals, additions):
            print(f"  {file_id}: {source} -> {target}")
        if not TEST_RUN:
            api_post(
                session,
                "add_tags/add_tags",
                {
                    "file_ids": [file_id],
                    "service_keys_to_actions_to_tags": {
                        service_key: {
                            add_action: additions,
                            remove_action: removals,
                        },
                    },
                },
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
