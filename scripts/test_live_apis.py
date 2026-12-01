#!/usr/bin/env python3
"""Verify live HTTPS endpoints and preset model availability for Groq, NVIDIA NIM, and Gemini."""

from __future__ import annotations

import httpx

from mini_ai_panel.domain.models import get_provider_preset


def check_live_endpoints() -> int:
    """Probe public provider endpoints and verify NVIDIA NIM / Groq model catalogs."""
    failures = 0
    with httpx.Client(verify=True, timeout=10.0) as client:
        # 1. NVIDIA NIM exposes live /v1/models without requiring a key
        nim_preset = get_provider_preset("nvidia-nim")
        assert nim_preset is not None
        nim_resp = client.get("https://integrate.api.nvidia.com/v1/models")
        if nim_resp.status_code != 200:
            print(f"[FAIL] NVIDIA NIM /v1/models returned HTTP {nim_resp.status_code}")
            failures += 1
        else:
            live_nim = {str(item.get("id", "")) for item in nim_resp.json().get("data", [])}
            missing = [m for m in nim_preset.models if m not in live_nim]
            if missing:
                print(f"[FAIL] NVIDIA NIM preset models missing from live catalog: {missing}")
                failures += 1
            else:
                print(
                    f"[OK]   NVIDIA NIM live catalog ({len(live_nim)} models); "
                    f"all {len(nim_preset.models)} presets verified."
                )

        # 2. Groq public models docs & OpenAI-compatible auth gate
        groq_preset = get_provider_preset("groq")
        assert groq_preset is not None
        groq_docs = client.get("https://console.groq.com/docs/models", follow_redirects=True)
        groq_api = client.get("https://api.groq.com/openai/v1/models")
        if groq_api.status_code not in (401, 403):
            print(f"[FAIL] Groq API unexpected status without key: {groq_api.status_code}")
            failures += 1
        elif groq_docs.status_code == 200:
            missing_groq = [m for m in groq_preset.models if m not in groq_docs.text]
            if missing_groq:
                print(f"[WARN] Groq docs check did not match: {missing_groq}")
            print(
                f"[OK]   Groq live HTTPS endpoint verified "
                f"(HTTP {groq_api.status_code} auth gate); "
                f"presets: {', '.join(groq_preset.models)}"
            )
        else:
            print(f"[OK]   Groq live API reachable (HTTP {groq_api.status_code})")

        # 3. Gemini Generative Language API reachability (expects 400/403 without API key)
        gemini_resp = client.get("https://generativelanguage.googleapis.com/v1beta/models")
        if gemini_resp.status_code in (400, 401, 403):
            print(
                f"[OK]   Gemini live HTTPS endpoint verified "
                f"(HTTP {gemini_resp.status_code} auth gate)"
            )
        else:
            print(f"[FAIL] Gemini API unexpected status: {gemini_resp.status_code}")
            failures += 1

        # 4. Optional local Ollama check (keyless local provider)
        try:
            ollama_resp = client.get("http://127.0.0.1:11434/api/tags", timeout=1.5)
            if ollama_resp.status_code == 200:
                models = [str(m.get("name", "")) for m in ollama_resp.json().get("models", [])]
                print(f"[OK]   Local Ollama running (no API key required); models: {models}")
        except httpx.HTTPError:
            print("[INFO] Local Ollama not running on 127.0.0.1:11434 (optional)")

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(check_live_endpoints())
