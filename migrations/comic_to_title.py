# /// script
# requires-python = ">=3.10"
# dependencies = ["requests"]

import os
import sys

import requests


API_URL = os.environ.get("HYDRUS_API_URL", "http://127.0.0.1:45869").rstrip("/")
API_KEY = os.environ.get("HYDRUS_API_KEY", "")
TEST_RUN = os.environ.get("TEST_RUN", "").strip().lower() in {"1", "true", "yes", "on"}

SOURCE_NAMESPACE = "comic:"
TARGET_NAMESPACE = "title:"
TAG_SERVICE = "comic"


def api_post(session: requests.Session, endpoint: str, payload: dict) -> dict:
    response = session.post(f"{API_URL}/api/{endpoint}", json=payload, timeout=60)
    response.raise_for_status()
    return response.json()


def extract_comic_tags(metadata: dict) -> list[str]:
    service_tags = metadata.get("tags") or {}
    comic_service = service_tags.get(TAG_SERVICE)
    if comic_service is None:
        return []

    found: list[str] = []

    def collect(value: object) -> None:
        if isinstance(value, str):
            if value.startswith(SOURCE_NAMESPACE):
                found.append(value)
        elif isinstance(value, list):
            for item in value:
                collect(item)
        elif isinstance(value, dict):
            for item in value.values():
                collect(item)

    collect(comic_service)
    return list(dict.fromkeys(found))


def main() -> int:
    if not API_KEY:
        print("HYDRUS_API_KEY is required.", file=sys.stderr)
        return 2

    session = requests.Session()
    session.headers["Hydrus-Client-API-Access-Key"] = API_KEY

    search = api_post(
        session,
        "search_files",
        {
            "tags": [f"{SOURCE_NAMESPACE}*"],
            "tag_service_name": TAG_SERVICE,
            "file_sort_type": "hash",
            "file_sort_asc": True,
        },
    )
    hashes = search.get("hashes") or []
    if not hashes:
        print("No comic:* tags found.")
        return 0

    changes: dict[str, tuple[list[str], list[str]]] = {}
    batch_size = 100
    for start in range(0, len(hashes), batch_size):
        batch = hashes[start : start + batch_size]
        result = api_post(
            session,
            "get_file_metadata",
            {
                "hashes": batch,
                "include_current": True,
                "include_service_names": [TAG_SERVICE],
            },
        )
        for metadata in result.get("metadata") or []:
            file_hash = metadata.get("hash")
            if not file_hash:
                continue
            source_tags = extract_comic_tags(metadata)
            if source_tags:
                removals = source_tags
                additions = [TARGET_NAMESPACE + tag[len(SOURCE_NAMESPACE) :] for tag in source_tags]
                changes[file_hash] = (additions, removals)

    print(
        f"{'Would migrate' if TEST_RUN else 'Migrating'} "
        f"{len(changes)} files from comic:* to title:* "
        f"({'TEST_RUN' if TEST_RUN else 'LIVE'})."
    )
    for file_hash, (additions, removals) in changes.items():
        for source, target in zip(removals, additions):
            print(f"  {file_hash}: {source} -> {target}")
        if not TEST_RUN:
            api_post(
                session,
                "add_tags/add_tags",
                {
                    "hashes": [file_hash],
                    "add_tags": additions,
                    "remove_tags": removals,
                    "add_service_names": [TAG_SERVICE],
                    "remove_service_names": [TAG_SERVICE],
                },
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
