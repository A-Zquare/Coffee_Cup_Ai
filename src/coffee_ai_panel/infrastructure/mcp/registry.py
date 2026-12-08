"""Scoped MCP integration registry (File Manager, Network Search, and custom tools)."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

import httpx

from coffee_ai_panel.application.ports import UserProfileRepoProtocol
from coffee_ai_panel.domain.models import MCPIntegration

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_DDG_LINK_RE = re.compile(
    r'<a[^>]*class="result__a"[^>]*href="([^"]*)"[^>]*>(.*?)</a>',
    re.DOTALL,
)
_DDG_SNIPPET_RE = re.compile(
    r'class="result__snippet"[^>]*>(.*?)</(?:a|div|span)>',
    re.DOTALL,
)
_NETWORK_SEARCH_INTENT_RE = re.compile(
    r"(?:@search\b|\bmcp\b|\bweb\s+search\b|\bsearch\s+(?:online|the\s+web|for)\b"
    r"|\blook\s*up\b|\blookup\b|\b(?:latest|current|recent|breaking)\s+news\b)",
    re.IGNORECASE,
)

DEFAULT_INTEGRATIONS: tuple[MCPIntegration, ...] = (
    MCPIntegration(
        id="file_manager",
        name="File Manager MCP",
        description="List and read files strictly inside your approved workspace folder.",
        category="Filesystem",
        enabled=True,
        scope_note="Scoped to approved folder only",
    ),
    MCPIntegration(
        id="network_search",
        name="Network Search MCP",
        description="Fetch quick web summary snippets for fresh documentation or facts.",
        category="Network",
        enabled=True,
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

    def list_scoped_files(self, limit: int = 25, subdir: str = "") -> list[str]:
        """Safely list top-level files inside the approved folder or a safe subfolder."""
        try:
            base = Path(self.get_allowed_dir()).expanduser().resolve()
            target = (base / subdir).resolve() if subdir else base
            if not target.is_dir() or (base not in target.parents and target != base):
                return []
            raw_entries = sorted(target.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return []

        entries: list[str] = []
        for entry in raw_entries:
            if entry.name.startswith("."):
                continue
            try:
                if entry.is_symlink():
                    resolved_entry = entry.resolve(strict=True)
                    if base not in resolved_entry.parents and resolved_entry != base:
                        continue
                suffix = "/" if entry.is_dir() else ""
            except OSError:
                continue
            entries.append(f"{entry.name}{suffix}")
            if len(entries) >= limit:
                break
        return entries

    async def gather_tool_context(self, user_query: str) -> str:
        """Collect MCP context when enabled and relevant to the user's request."""
        enabled_ids = self._load_enabled_ids()
        if not enabled_ids:
            return ""
        chunks: list[str] = []
        q_lower = user_query.lower()

        if "file_manager" in enabled_ids and any(
            kw in q_lower
            for kw in (
                "@files",
                "file",
                "files",
                "folder",
                "desktop",
                "downloads",
                "documents",
                "directory",
                "workspace",
            )
        ):
            subdir = ""
            for folder_name in ("Desktop", "Downloads", "Documents"):
                if folder_name.lower() in q_lower:
                    subdir = folder_name
                    break
            files = self.list_scoped_files(limit=25, subdir=subdir)
            scope_path = (
                str(Path(self.get_allowed_dir()) / subdir) if subdir else self.get_allowed_dir()
            )
            if files:
                chunks.append(f"[File Manager MCP ({scope_path})]: " + ", ".join(files))
            else:
                chunks.append(f"[File Manager MCP ({scope_path})]: (empty or not found)")

        if "network_search" in enabled_ids and _NETWORK_SEARCH_INTENT_RE.search(user_query):
            snippet = await self._quick_web_lookup(user_query)
            if snippet:
                chunks.append(f"[Network Search MCP]: {snippet}")

        return "\n".join(chunks)

    @staticmethod
    async def _quick_web_lookup(query: str) -> str:
        clean_q = (
            query.replace("@search", "")
            .replace("with the mcp", "")
            .replace("using mcp", "")
            .strip()
        )
        if not clean_q:
            return ""
        try:
            async with httpx.AsyncClient(
                timeout=8.0,
                headers={"User-Agent": "CoffeeAI/0.1 (Linux Desktop)"},
                follow_redirects=True,
            ) as client:
                resp = await client.get(
                    "https://api.duckduckgo.com/",
                    params={"q": clean_q, "format": "json", "no_html": "1"},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    abstract = str(data.get("AbstractText") or "").strip()
                    if abstract:
                        return abstract[:400]
                    topics = data.get("RelatedTopics") or []
                    for item in topics[:2]:
                        if isinstance(item, dict) and item.get("Text"):
                            return str(item["Text"])[:300]

                html_resp = await client.get(
                    "https://html.duckduckgo.com/html/",
                    params={"q": clean_q},
                )
                if html_resp.status_code == 200:
                    titles = _DDG_LINK_RE.findall(html_resp.text)
                    snippets = _DDG_SNIPPET_RE.findall(html_resp.text)
                    results: list[str] = []
                    for i, (_href, raw_t) in enumerate(titles[:3]):
                        t = html.unescape(_HTML_TAG_RE.sub("", raw_t)).strip()
                        s = (
                            html.unescape(_HTML_TAG_RE.sub("", snippets[i])).strip()
                            if i < len(snippets)
                            else ""
                        )
                        if t:
                            results.append(f"{t}: {s}" if s else t)
                    if results:
                        return " | ".join(results)[:600]
        except Exception:
            return ""
        return ""

    def _load_enabled_ids(self) -> set[str]:
        if self._profile_repo is None:
            return {"file_manager", "network_search"}
        raw = self._profile_repo.get("mcp_enabled_ids", "")
        if not raw:
            return {"file_manager", "network_search"}
        try:
            parsed = json.loads(raw)
            return {str(x) for x in parsed} if isinstance(parsed, list) else set()
        except Exception:
            return set()
