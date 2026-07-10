#!/usr/bin/env python3
"""
Upload HR policy Markdown documents to a Google Cloud Agent Search data store.

Usage
-----
    # Preview what would be uploaded (no GCP calls made):
    python scripts/ingest_policies.py --dry-run

    # Upload to Agent Search:
    AGENT_SEARCH_PROJECT=my-project \
    AGENT_SEARCH_ENGINE_ID=my-engine-id \
    python scripts/ingest_policies.py

Required environment variables (skipped in --dry-run):
    AGENT_SEARCH_PROJECT     GCP project that owns the data store
    AGENT_SEARCH_ENGINE_ID   Data store ID (same value used as the engine ID
                             when the data store and engine share an ID, which
                             is the default in Agent Builder)

Optional environment variables:
    AGENT_SEARCH_LOCATION    Data store region (default: global)

CLI flags:
    --dry-run                Validate config and list documents; do not upload.
    --data-store-id ID       Override AGENT_SEARCH_ENGINE_ID for the data store.

Documents are keyed by their filename stem (e.g. "direct_deposit_change") so
re-running this script updates existing documents rather than creating duplicates.
The reconciliation mode is INCREMENTAL: existing documents not in the batch are
left untouched.

IAM prerequisite (when not using --dry-run):
    The caller must have roles/discoveryengine.editor on the project.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
_POLICIES_DIR = _REPO_ROOT / "data" / "policies"


# ── CLI ────────────────────────────────────────────────────────────────────────


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Upload HR policy documents to an Agent Search data store.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate config and list documents without uploading anything.",
    )
    parser.add_argument(
        "--data-store-id",
        default="",
        metavar="ID",
        help=(
            "Data store ID to import into. "
            "Defaults to the AGENT_SEARCH_ENGINE_ID environment variable."
        ),
    )
    return parser.parse_args()


# ── Document discovery ─────────────────────────────────────────────────────────


def _extract_title(text: str, stem: str) -> str:
    """Return the first H1 heading, or a title-cased filename fallback."""
    for line in text.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return stem.replace("_", " ").title()


def _extract_citation(text: str, title: str) -> str:
    """Return the Policy Reference line, or a generic citation fallback."""
    for line in text.splitlines():
        if line.startswith("Policy Reference:"):
            return line.strip()
    return f"HR Policy: {title}"


def _make_doc_id(stem: str) -> str:
    """Sanitise the filename stem into a valid Discovery Engine document ID."""
    doc_id = re.sub(r"[^a-z0-9_-]", "-", stem.lower())
    return doc_id[:63]  # Discovery Engine document IDs are limited to 63 characters


def discover_documents(
    policies_dir: Path,
) -> list[tuple[str, Path, str, str, str]]:
    """
    Scan policies_dir for *.md files.

    Returns a list of (doc_id, path, title, citation, content) tuples,
    sorted alphabetically by filename.
    """
    if not policies_dir.is_dir():
        print(f"ERROR: Policies directory not found: {policies_dir}", file=sys.stderr)
        sys.exit(1)

    results: list[tuple[str, Path, str, str, str]] = []
    for path in sorted(policies_dir.glob("*.md")):
        try:
            content = path.read_text(encoding="utf-8")
        except OSError as exc:
            print(f"WARNING: Cannot read {path.name}: {exc}", file=sys.stderr)
            continue
        title = _extract_title(content, path.stem)
        citation = _extract_citation(content, title)
        doc_id = _make_doc_id(path.stem)
        results.append((doc_id, path, title, citation, content))

    return results


# ── Configuration validation ───────────────────────────────────────────────────


def validate_and_print_config(
    project: str,
    location: str,
    data_store_id: str,
    dry_run: bool,
) -> None:
    """
    Print the resolved configuration.
    Exit with an error if required fields are missing (unless --dry-run).
    """
    print("Configuration:")
    print(f"  AGENT_SEARCH_PROJECT  : {project or '(not set)'}")
    print(f"  Data store ID         : {data_store_id or '(not set)'}")
    print(f"  AGENT_SEARCH_LOCATION : {location}")
    print(f"  Dry-run               : {dry_run}")
    print()

    if not dry_run:
        missing: list[str] = []
        if not project:
            missing.append("AGENT_SEARCH_PROJECT")
        if not data_store_id:
            missing.append("AGENT_SEARCH_ENGINE_ID (or --data-store-id)")
        if missing:
            sys.stdout.flush()
            print(
                f"ERROR: Missing required environment variable(s): {', '.join(missing)}",
                file=sys.stderr,
            )
            sys.exit(1)


# ── Discovery Engine import ────────────────────────────────────────────────────


def _branch_path(project: str, location: str, data_store_id: str) -> str:
    return (
        f"projects/{project}"
        f"/locations/{location}"
        f"/collections/default_collection"
        f"/dataStores/{data_store_id}"
        f"/branches/default_branch"
    )


def _build_document(doc_id: str, title: str, citation: str, content: str):
    """
    Build a Discovery Engine Document with raw text content and title metadata.

    The title and citation are stored in json_data so Agent Search can surface
    them as source metadata in extractive answer results.
    """
    from google.cloud import discoveryengine_v1  # lazy: not needed for --dry-run

    return discoveryengine_v1.Document(
        id=doc_id,
        json_data=json.dumps({"title": title, "citation": citation}),
        content=discoveryengine_v1.Document.Content(
            raw_bytes=content.encode("utf-8"),
            mime_type="text/plain",
        ),
    )


def run_import(
    records: list[tuple[str, Path, str, str, str]],
    project: str,
    location: str,
    data_store_id: str,
) -> None:
    """Submit a single batch import LRO to Agent Search and wait for its result."""
    from google.cloud import discoveryengine_v1  # lazy: not needed for --dry-run

    client = discoveryengine_v1.DocumentServiceClient()
    parent = _branch_path(project, location, data_store_id)

    print(f"Target branch:")
    print(f"  {parent}")
    print()

    built: list = []
    for doc_id, path, title, citation, content in records:
        size_bytes = len(content.encode("utf-8"))
        built.append(_build_document(doc_id, title, citation, content))
        print(f"  Queued  {path.name:<40}  {size_bytes:>6} bytes  [{doc_id}]")

    print()
    print(f"Submitting import of {len(built)} document(s)…")

    request = discoveryengine_v1.ImportDocumentsRequest(
        parent=parent,
        inline_source=discoveryengine_v1.ImportDocumentsRequest.InlineSource(
            documents=built,
        ),
        reconciliation_mode=(
            discoveryengine_v1.ImportDocumentsRequest.ReconciliationMode.INCREMENTAL
        ),
    )

    try:
        operation = client.import_documents(request=request)
    except Exception as exc:
        print(f"\nERROR: Failed to start import operation: {exc}", file=sys.stderr)
        sys.exit(1)

    print(f"Operation: {operation.operation.name}")
    print("Waiting for completion (timeout 300 s)…")

    try:
        result = operation.result(timeout=300)
    except Exception as exc:
        print(f"\nERROR: Import operation failed: {exc}", file=sys.stderr)
        sys.exit(1)

    print()
    if result.error_samples:
        print(f"Import finished with {len(result.error_samples)} error(s):")
        for err in result.error_samples:
            print(f"  - {err.message}")
        sys.exit(1)
    else:
        print(f"Import complete. {len(built)} document(s) upserted successfully.")


# ── Entry point ────────────────────────────────────────────────────────────────


def main() -> None:
    args = _parse_args()

    project = os.environ.get("AGENT_SEARCH_PROJECT", "")
    location = os.environ.get("AGENT_SEARCH_LOCATION", "global")
    data_store_id = args.data_store_id or os.environ.get("AGENT_SEARCH_ENGINE_ID", "")

    validate_and_print_config(project, location, data_store_id, args.dry_run)

    print(f"Scanning: {_POLICIES_DIR}")
    records = discover_documents(_POLICIES_DIR)

    if not records:
        print("No *.md files found in the policies directory. Nothing to import.")
        return

    print(f"Found {len(records)} document(s):\n")
    for doc_id, path, title, citation, content in records:
        size_bytes = len(content.encode("utf-8"))
        print(f"  [{doc_id}]")
        print(f"    File    : {path.name}")
        print(f"    Title   : {title}")
        print(f"    Citation: {citation}")
        print(f"    Size    : {size_bytes} bytes")
        print()

    if args.dry_run:
        print("Dry-run complete. No documents were uploaded.")
        return

    run_import(records, project, location, data_store_id)


if __name__ == "__main__":
    main()
