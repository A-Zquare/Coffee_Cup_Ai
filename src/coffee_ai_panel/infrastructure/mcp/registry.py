"""Scoped MCP integration registry (File Manager, Network Search, and custom tools)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx

from coffee_ai_panel.application.ports import UserProfileRepoProtocol
from coffee_ai_panel.domain.models import MCPIntegration

DEFAULT_INTEGRATIONS: tuple[MCPIntegration, ...] = (
    MCPIntegration(
        id="file_manager",
        name="File Manager MCP",
        description="List and read files strictly inside your approved workspace folder.",
        category="Filesystem",
        enabled=False,
        scope_note="Scoped to approved folder only",
    ),
    MCPIntegration(
        id="network_search",
        name="Network Search MCP",
        description="Fetch quick web summary snippets for fresh documentation or facts.",
        category="Network",
        enabled=False,
        scope_note="Opt-in outbound DuckDuckGo query",
    ),
)


class MCPIntegrationRegistry:
    """Manage enabled MCP integrations and execute safe, scoped tool lookups."""

    def __init__(self, profile_repo: UserProfileRepoProtocol | None = None) -> None:
        self._profile_repo = profile_repo

    def list_integrations(self) -> list[MCPIntegration]:
        """Return all integrations with persisted enabled states and scopes."""
        enabled_ids = self._load_enabled_ids()
        allowed_dir = self.get_allowed_dir()
        result: list[MCPIntegration] = []
        for item in DEFAULT_INTEGRATIONS:
            scope = allowed_dir if item.id == "file_manager" and allowed_dir else item.scope_note
            result.append(
                MCPIntegration(
                    id=item.id,
                    name=item.name,
                    description=item.description,
                    category=item.category,
                    enabled=item.id in enabled_ids,
                    scope_note=scope,
                )
            )
        return result

    def set_enabled(self, integration_id: str, enabled: bool) -> None:
        """Enable or disable an integration by ID."""
        enabled_ids = self._load_enabled_ids()
        if enabled:
            enabled_ids.add(integration_id)
        else:
            enabled_ids.discard(integration_id)
        if self._profile_repo is not None:
            self._profile_repo.set("mcp_enabled_ids", json.dumps(sorted(enabled_ids)))

    def get_allowed_dir(self) -> str:
        """Return the approved folder path for File Manager MCP."""
        if self._profile_repo is None:
            return str(Path.home())
        saved = self._profile_repo.get("mcp_allowed_dir", "").strip()
        return saved or str(Path.home())

    def set_allowed_dir(self, folder_path: str) -> None:
        """Update the approved folder path for File Manager MCP."""
        if self._profile_repo is not None:
            self._profile_repo.set("mcp_allowed_dir", folder_path.strip())

    def list_scoped_files(self, limit: int = 25) -> list[str]:
        """Safely list top-level files inside the approved folder."""
        root = Path(self.get_allowed_dir()).expanduser().resolve()
        if not root.is_dir():
            return []
        entries: list[str] = []
        for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if entry.name.startswith("."):
                continue
            suffix = "/" if entry.is_dir() else ""
            entries.append(f"{entry.name}{suffix}")
            if len(entries) >= limit:
                break
        return entries

    async def gather_tool_context(self, user_query: str) -> str:
        """Collect opt-in MCP context when enabled and explicitly requested."""
        enabled_ids = self._load_enabled_ids()
        if not enabled_ids:
            return ""
        chunks: list[str] = []
        q_lower = user_query.lower()

        if "file_manager" in enabled_ids and any(
            kw in q_lower for kw in ("@files", "my files", "in folder", "directory", "workspace")
        ):
            files = self.list_scoped_files(limit=20)
            if files:
                chunks.append(
                    f"[File Manager MCP ({self.get_allowed_dir()})]: " + ", ".join(files)
                )

        if "network_search" in enabled_ids and any(
            kw in q_lower for kw in ("@search", "search web", "latest ", "current ")
        ):
            snippet = await self._quick_web_lookup(user_query)
            if snippet:
                chunks.append(f"[Network Search MCP]: {snippet}")

        return "\n".join(chunks)

    @staticmethod
    async def _quick_web_lookup(query: str) -> str:
        clean_q = query.replace("@search", "").strip()
        if not clean_q:
            return ""
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                resp = await client.get(
                    "https://api.duckduckgo.com/",
                    params={"q": clean_q, "format": "json", "no_html": "1"},
                )
                if resp.status_code != 200:
                    return ""
                data = resp.json()
                abstract = str(data.get("AbstractText") or "").strip()
                if abstract:
                    return abstract[:400]
                topics = data.get("RelatedTopics") or []
                for item in topics[:2]:
                    if isinstance(item, dict) and item.get("Text"):
                        return str(item["Text"])[:300]
        except Exception:
            return ""
        return ""

    def _load_enabled_ids(self) -> set[str]:
        if self._profile_repo is None:
            return set()
        raw = self._profile_repo.get("mcp_enabled_ids", "[]")
        try:
            parsed = json.loads(raw)
            return {str(x) for x in parsed} if isinstance(parsed, list) else set()
        except Exception:
            return set()
