"""Local state store, manual-edit diffing (`pull_and_diff`), and optimistic conflict detection."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .errors import ConflictError
from .sections import PageTree, collect_section_metadata, get_section_id, section_to_compact


class SyncStateStore:
    """Persists last-seen section hashes & compact snapshots in `.fbmcp/state.json`."""

    def __init__(self, state_file: Path) -> None:
        self.state_file = state_file

    def _load(self) -> dict[str, Any]:
        if not self.state_file.exists():
            return {"version": 1, "pages": {}}
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("pages"), dict):
                return data
        except (json.JSONDecodeError, OSError):
            pass
        return {"version": 1, "pages": {}}

    def _save(self, data: dict[str, Any]) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.state_file)

    def get_page_state(self, page: str) -> dict[str, Any] | None:
        return self._load()["pages"].get(page)

    def record_page_snapshot(
        self,
        page: str,
        tree: PageTree,
        *,
        modified: str | None = None,
    ) -> dict[str, Any]:
        """Record the full set of current sections as last-seen by the agent."""
        state = self._load()
        sections_map: dict[str, Any] = {}
        order: list[str] = []
        for child in tree.root.get("children") or []:
            if not isinstance(child, dict):
                continue
            meta = collect_section_metadata(child)
            sid = meta["section_id"]
            order.append(sid)
            sections_map[sid] = {
                "hash": meta["hash"],
                "name": meta["name"],
                "el": meta["el"],
                "block_count": meta["block_count"],
                "compact": section_to_compact(child),
            }

        entry = {
            "modified": modified,
            "recorded_at": datetime.now(UTC).isoformat(),
            "order": order,
            "sections": sections_map,
        }
        state["pages"][page] = entry
        self._save(state)
        return entry

    def record_section(
        self,
        page: str,
        block: dict[str, Any],
        *,
        modified: str | None = None,
    ) -> None:
        """Record a single section hash/snapshot after reading or writing it."""
        state = self._load()
        page_entry = state["pages"].setdefault(
            page,
            {
                "modified": modified,
                "recorded_at": datetime.now(UTC).isoformat(),
                "order": [],
                "sections": {},
            },
        )
        if modified is not None:
            page_entry["modified"] = modified
        page_entry["recorded_at"] = datetime.now(UTC).isoformat()
        meta = collect_section_metadata(block)
        sid = meta["section_id"]
        page_entry["sections"][sid] = {
            "hash": meta["hash"],
            "name": meta["name"],
            "el": meta["el"],
            "block_count": meta["block_count"],
            "compact": section_to_compact(block),
        }
        if sid not in page_entry["order"]:
            page_entry["order"].append(sid)
        self._save(state)

    def forget_page(self, page: str) -> None:
        state = self._load()
        if page in state["pages"]:
            del state["pages"][page]
            self._save(state)


def compute_compact_diff(
    previous: dict[str, Any] | None,
    current: dict[str, Any],
    *,
    max_entries: int = 30,
) -> list[dict[str, Any]]:
    """Compute a concise structural diff between two compact section trees."""
    if previous is None:
        return [{"path": "section", "change": "no_local_baseline"}]

    changes: list[dict[str, Any]] = []

    def _diff(old: Any, new: Any, path: str) -> None:
        if len(changes) >= max_entries:
            return
        if isinstance(old, dict) and isinstance(new, dict):
            keys = sorted((set(old.keys()) | set(new.keys())) - {"ref"})
            for key in keys:
                if len(changes) >= max_entries:
                    return
                child_path = f"{path}.{key}"
                if key not in old:
                    changes.append({"path": child_path, "change": "added", "after": new[key]})
                elif key not in new:
                    changes.append({"path": child_path, "change": "removed", "before": old[key]})
                else:
                    _diff(old[key], new[key], child_path)
            return

        if isinstance(old, list) and isinstance(new, list):
            if len(old) != len(new):
                changes.append(
                    {
                        "path": path,
                        "change": "length_changed",
                        "before_len": len(old),
                        "after_len": len(new),
                    }
                )
            for idx in range(min(len(old), len(new))):
                if len(changes) >= max_entries:
                    return
                _diff(old[idx], new[idx], f"{path}[{idx}]")
            return

        if old != new:
            changes.append({"path": path, "change": "modified", "before": old, "after": new})

    _diff(previous, current, "section")
    return changes


def diff_page_against_state(
    page: str,
    live_tree: PageTree,
    store: SyncStateStore,
    *,
    live_modified: str | None = None,
    update_baseline: bool = True,
) -> dict[str, Any]:
    """Compare live Frappe draft sections against the agent's last-seen state."""
    prior = store.get_page_state(page)
    prior_sections: dict[str, Any] = (prior or {}).get("sections", {})
    prior_order: list[str] = (prior or {}).get("order", [])

    live_sections: dict[str, dict[str, Any]] = {}
    live_order: list[str] = []
    for child in live_tree.root.get("children") or []:
        if not isinstance(child, dict):
            continue
        meta = collect_section_metadata(child)
        sid = meta["section_id"]
        live_order.append(sid)
        live_sections[sid] = {"meta": meta, "compact": section_to_compact(child)}

    results: list[dict[str, Any]] = []
    has_user_changes = False

    if prior is None:
        # First time observing this page: baseline everything as unchanged/initial
        for sid in live_order:
            meta = live_sections[sid]["meta"]
            results.append(
                {
                    "section_id": sid,
                    "status": "initial_baseline",
                    "hash": meta["hash"],
                    "name": meta["name"],
                }
            )
    else:
        for sid in live_order:
            live_entry = live_sections[sid]
            live_hash = live_entry["meta"]["hash"]
            if sid not in prior_sections:
                has_user_changes = True
                results.append(
                    {
                        "section_id": sid,
                        "status": "added_by_user",
                        "hash": live_hash,
                        "name": live_entry["meta"]["name"],
                    }
                )
            elif prior_sections[sid].get("hash") != live_hash:
                has_user_changes = True
                diff = compute_compact_diff(
                    prior_sections[sid].get("compact"),
                    live_entry["compact"],
                )
                results.append(
                    {
                        "section_id": sid,
                        "status": "modified_by_user",
                        "previous_hash": prior_sections[sid].get("hash"),
                        "hash": live_hash,
                        "name": live_entry["meta"]["name"],
                        "diff": diff,
                    }
                )
            else:
                results.append(
                    {
                        "section_id": sid,
                        "status": "unchanged",
                        "hash": live_hash,
                        "name": live_entry["meta"]["name"],
                    }
                )

        for sid, prev_sec in prior_sections.items():
            if sid not in live_sections:
                has_user_changes = True
                results.append(
                    {
                        "section_id": sid,
                        "status": "removed_by_user",
                        "previous_hash": prev_sec.get("hash"),
                        "name": prev_sec.get("name", ""),
                    }
                )

    reordered = (
        prior is not None
        and not has_user_changes
        and prior_order != live_order
    )
    if reordered:
        has_user_changes = True

    if update_baseline:
        store.record_page_snapshot(page, live_tree, modified=live_modified)

    return {
        "page": page,
        "has_user_changes": has_user_changes,
        "reordered": reordered,
        "live_order": live_order,
        "modified": live_modified,
        "sections": results,
    }


def assert_section_hash_matches(
    page: str,
    section_block: dict[str, Any],
    expected_hash: str,
    store: SyncStateStore,
) -> None:
    """Refuse mutation with a rich diff if the live section changed since the agent read it."""
    sid = get_section_id(section_block)
    live_meta = collect_section_metadata(section_block)
    live_hash = live_meta["hash"]

    if live_hash == expected_hash:
        return

    prior = store.get_page_state(page)
    prior_compact = ((prior or {}).get("sections") or {}).get(sid, {}).get("compact")
    live_compact = section_to_compact(section_block)
    diff = compute_compact_diff(prior_compact, live_compact)

    raise ConflictError(
        f"Section {sid!r} on page {page!r} was modified outside this turn "
        f"(expected hash {expected_hash!r}, live hash {live_hash!r}). "
        "Call get_section or pull_and_diff to inspect the latest version before retrying.",
        details={
            "page": page,
            "section_id": sid,
            "expected_hash": expected_hash,
            "live_hash": live_hash,
            "diff": diff,
            "live_section": live_compact,
        },
    )
