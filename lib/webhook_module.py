# lib/webhook_module.py
"""
The Webhook notifier: POSTs an alert to any URL as JSON made of your own keys and values (placeholders filled in),
with an optional secret sent as "Authorization: Bearer <secret>" (and "X-Webhook-Secret"). With "also send the
audio file" it's multipart form data instead: the keys as fields plus the file in "audio".

Same idea as the Make notifier, without anything Make-specific, for your own website (e.g. the ECRXN Dispatch
Calls WordPress plugin), a home-made script, Zapier, etc.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import requests

from lib.alert_audio import fetch_audio
from lib.dispatch_text_render import expand_template

module_logger = logging.getLogger("icad_dispatch.webhook_module")

USER_AGENT = "ECRXN-Dispatch-Webhook"

# keys a new system starts with (the ECRXN Dispatch Calls WordPress plugin reads these)
DEFAULT_FIELDS: List[Dict[str, str]] = [
    {"key": "departments", "value": "{trigger_list}"},
    {"key": "time", "value": "{timestamp_readable}"},
    {"key": "timestamp", "value": "{timestamp}"},
    {"key": "audio_url", "value": "{audio_url}"},
    {"key": "transcript", "value": "{transcript}"},
    {"key": "address", "value": "{address}"},
    {"key": "incident", "value": "{incident_type}"},
    {"key": "talkgroup", "value": "{talkgroup_name}"},
    {"key": "system", "value": "{system_name}"},
]


def parse_fields(raw: Any) -> List[Dict[str, str]]:
    """[{key, value}] from a list or its JSON text; rows without a key are dropped."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "[]")
        except ValueError:
            raw = []
    out = []
    for r in raw or []:
        if isinstance(r, dict):
            k = str(r.get("key") or "").strip()
            if k:
                out.append({"key": k, "value": str(r.get("value") or "")})
    return out


@dataclass
class WebhookSettings:
    enabled: bool
    url: Optional[str]
    secret: Optional[str]
    fields: List[Dict[str, str]] = field(default_factory=list)
    attach_audio: bool = False


class WebhookSender:
    def __init__(self, settings: WebhookSettings, *, logger: Optional[logging.Logger] = None):
        self.settings = settings
        self.log = logger or module_logger

    @property
    def enabled(self) -> bool:
        return bool(self.settings.enabled and self.settings.url)

    @staticmethod
    def from_system_row(system_row: Dict[str, Any], *, logger: Optional[logging.Logger] = None) -> "WebhookSender":
        w = (system_row or {}).get("webhook") or {}
        return WebhookSender(WebhookSettings(
            enabled=bool(int(w.get("enabled") or 0)),
            url=(w.get("webhook_url") or None),
            secret=(w.get("secret") or None),
            fields=parse_fields(w.get("fields")),
            attach_audio=bool(int(w.get("attach_audio") or 0)),
        ), logger=logger)

    def payload(self, ctx: Dict[str, Any]) -> Dict[str, Any]:
        """The keys with their placeholders filled in; keys that come out empty are left out (like Make)."""
        out: Dict[str, Any] = {}
        for f in self.settings.fields:
            try:
                val = str(expand_template(f["value"], ctx) or "").strip()
            except Exception as e:
                self.log.warning("Webhook: couldn't fill %r: %s", f["key"], e)
                val = f["value"]
            if val:
                out[f["key"]] = val
        return out

    def send(self, ctx: Dict[str, Any], *, timeout_s: int = 15, max_retries: int = 2) -> bool:
        if not self.enabled:
            self.log.debug("Webhook: off or no URL; skipping")
            return False
        payload = self.payload(ctx)
        if not payload:
            self.log.debug("Webhook: no keys; skipping")
            return False

        headers = {"User-Agent": USER_AGENT}
        if self.settings.secret:
            headers["Authorization"] = f"Bearer {self.settings.secret}"
            headers["X-Webhook-Secret"] = str(self.settings.secret)
        audio = fetch_audio(ctx, log=self.log) if self.settings.attach_audio else None

        for attempt in range(1, max_retries + 2):
            try:
                if audio:
                    resp = requests.post(self.settings.url, data=payload, files={"audio": audio}, headers=headers,
                                         timeout=max(timeout_s, 30))
                else:
                    resp = requests.post(self.settings.url, json=payload, headers=headers, timeout=timeout_s)
                if 200 <= resp.status_code < 300:
                    return True
                if resp.status_code in (429, 502, 503, 504) and attempt <= max_retries:
                    time.sleep(min(10.0, 1.5 * attempt))
                    continue
                self.log.warning("Webhook: HTTP %s %s", resp.status_code, (resp.text or "")[:300])
                return False
            except requests.RequestException as e:
                self.log.debug("Webhook: request error %r (attempt %d)", e, attempt)
                if attempt <= max_retries:
                    time.sleep(1.0)
        self.log.warning("Webhook: gave up after %d attempts", max_retries + 1)
        return False
