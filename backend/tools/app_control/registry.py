"""
tools/app_control/registry.py — AppRegistry.

Loads apps.yaml once and is the SINGLE place that decides whether a given
(app, action) pair is allowed. AppControlTool (tools/implementations/
app_control_tool.py) never touches the OS directly and never trusts a raw
string from the model beyond matching it against this registry — this is
the "AURA decides what you mean -> App Control validates -> Windows
performs only an allowed operation" boundary from the design doc.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

import yaml

APPS_YAML_PATH = Path(__file__).parent / "apps.yaml"


class AppNotFoundError(Exception):
    pass


class ActionNotAllowedError(Exception):
    pass


class AppRegistry:
    def __init__(self, apps: dict):
        self._apps = apps
        # alias (lowercased) -> app key, built once at load time so
        # resolve_alias() never re-parses YAML per call.
        self._alias_index: dict[str, str] = {}
        for key, cfg in apps.items():
            names = [cfg.get("name", key), key] + list(cfg.get("aliases", []))
            for n in names:
                self._alias_index[n.lower()] = key

    @classmethod
    def load(cls, path: Path = APPS_YAML_PATH) -> "AppRegistry":
        if not path.exists():
            return cls({})
        with open(path, "r") as f:
            data = yaml.safe_load(f) or {}
        return cls(data.get("apps", {}))

    def all_aliases(self) -> list[str]:
        return list(self._alias_index.keys())

    def resolve_alias(self, text: str) -> Optional[str]:
        """Longest-alias-first match, so 'youtube music' wins over a
        shorter alias sharing a substring, if one is ever added."""
        for alias in sorted(self._alias_index, key=len, reverse=True):
            if re.search(rf"\b{re.escape(alias)}\b", text):
                return self._alias_index[alias]
        return None

    def get(self, app_key: str) -> dict:
        if app_key not in self._apps:
            raise AppNotFoundError(app_key)
        return self._apps[app_key]

    def check_action_allowed(self, app_key: str, action: str) -> None:
        app = self.get(app_key)
        allowed = app.get("actions", [])
        if action not in allowed:
            raise ActionNotAllowedError(
                f"'{action}' isn't an allowed action for {app.get('name', app_key)}. "
                f"Allowed: {', '.join(allowed) or 'none'}."
            )

    def missing_executables(self) -> list[str]:
        """Apps with an `executable` path that doesn't exist on THIS
        machine — surfaced via AppControlTool.status so a broken path is
        visible in /system/capabilities instead of failing silently the
        first time someone says 'open Steam'."""
        missing = []
        for key, cfg in self._apps.items():
            exe = cfg.get("executable")
            if exe and not Path(exe).exists():
                missing.append(key)
        return missing
