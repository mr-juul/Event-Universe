"""Publishes a site's domain through Cloudflare: a proxied DNS CNAME to the Tunnel and a public-hostname rule in the
Tunnel's ingress that sends the domain to the public website server. The Control Center hostname is never touched.

Credentials are read from environment variables at the moment of use and are never stored, logged or returned.
Every call is idempotent, so a repeated activation changes nothing that is already correct."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

API = "https://api.cloudflare.com/client/v4"
PUBLIC_SERVICE = "http://127.0.0.1:8800"
ENV_TOKEN, ENV_ACCOUNT, ENV_TUNNEL = ("EVENT_UNIVERSE_CF_API_TOKEN", "EVENT_UNIVERSE_CF_ACCOUNT_ID",
                                      "EVENT_UNIVERSE_CF_TUNNEL_ID")


def _load_dotenv(path: Path | None = None) -> dict[str, str]:
    """Load .env.cloudflare if it exists (for backup_dir or home)."""
    if path is None:
        path = Path.home() / ".event-universe" / ".env.cloudflare"
    if not path.exists():
        return {}
    vars = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            vars[key.strip()] = value.strip()
    return vars


class HostingError(ValueError):
    pass


class CloudflareConfig:
    def __init__(self, token: str, account_id: str, tunnel_id: str, public_service: str = PUBLIC_SERVICE) -> None:
        self.token, self.account_id, self.tunnel_id = token, account_id, tunnel_id
        self.public_service = public_service

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, backup_dir: Path | None = None) -> "CloudflareConfig | None":
        env = os.environ if env is None else env
        # Try environment variables first, then fall back to .env.cloudflare
        dotenv = _load_dotenv(backup_dir / ".env.cloudflare" if backup_dir else None)
        values = [(env.get(name) or dotenv.get(name) or "").strip() for name in (ENV_TOKEN, ENV_ACCOUNT, ENV_TUNNEL)]
        return cls(*values) if all(values) else None

    @property
    def tunnel_target(self) -> str:
        return f"{self.tunnel_id}.cfargotunnel.com"


Transport = Callable[[str, str, Any], Any]


class CloudflareClient:
    def __init__(self, config: CloudflareConfig, transport: Transport | None = None) -> None:
        self.config = config
        self._transport = transport or self._http

    def _http(self, method: str, path: str, body: Any) -> Any:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = Request(API + path, data=data, method=method, headers={
            "Authorization": f"Bearer {self.config.token}", "Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=20) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            raise HostingError(f"Cloudflare svarede {exc.code}. Tjek at API-tokenet har de rigtige rettigheder.") from None
        except (URLError, OSError, ValueError):
            raise HostingError("Cloudflare kunne ikke nås. Prøv igen om lidt.") from None
        if not payload.get("success"):
            errors = payload.get("errors") or [{}]
            raise HostingError(f"Cloudflare afviste kaldet: {errors[0].get('message', 'ukendt fejl')}")
        return payload.get("result")

    def call(self, method: str, path: str, body: Any = None) -> Any:
        return self._transport(method, path, body)

    def zone_id(self, domain: str) -> str:
        """The Cloudflare zone that contains the domain: the longest suffix that is a zone in the account."""
        labels = domain.split(".")
        for start in range(len(labels) - 1):
            name = ".".join(labels[start:])
            zones = self.call("GET", "/zones?" + urlencode({"name": name, "status": "active"})) or []
            if zones:
                return zones[0]["id"]
        raise HostingError(f"{domain} findes ikke som aktivt domæne i Cloudflare-kontoen. Tilføj domænet i "
                           "Cloudflare først (og ret nameservers hos registrar), og prøv igen.")

    def ensure_cname(self, zone_id: str, name: str) -> str:
        target = self.config.tunnel_target
        found = self.call("GET", f"/zones/{zone_id}/dns_records?" + urlencode({"type": "CNAME", "name": name})) or []
        body = {"type": "CNAME", "name": name, "content": target, "proxied": True, "ttl": 1}
        if not found:
            self.call("POST", f"/zones/{zone_id}/dns_records", body)
            return "oprettet"
        record = found[0]
        if record.get("content") == target and record.get("proxied") is True:
            return "uændret"
        self.call("PUT", f"/zones/{zone_id}/dns_records/{record['id']}", body)
        return "rettet"

    def ensure_ingress(self, hostnames: list[str], backup_dir: Path | None = None) -> str:
        """Adds one rule per hostname before the catch-all. Existing rules (for example the Control Center) are kept
        as they are; a hostname that already points somewhere else is reported instead of overwritten."""
        path = f"/accounts/{self.config.account_id}/cfd_tunnel/{self.config.tunnel_id}/configurations"
        current = self.call("GET", path) or {}
        config = dict(current.get("config") or {})
        ingress = list(config.get("ingress") or [])
        catch_all = ingress[-1] if ingress and not ingress[-1].get("hostname") else {"service": "http_status:404"}
        rules = [rule for rule in ingress if rule.get("hostname")]
        changed = False
        for host in hostnames:
            existing = [rule for rule in rules if rule["hostname"] == host]
            if existing:
                if existing[0].get("service") != self.config.public_service:
                    raise HostingError(f"{host} er allerede sat op i Tunnel med en anden service og er ikke ændret.")
                continue
            rules.append({"hostname": host, "service": self.config.public_service})
            changed = True
        if not changed:
            return "uændret"
        if backup_dir is not None:
            _backup(backup_dir, config)
        config["ingress"] = rules + [catch_all]
        self.call("PUT", path, {"config": config})
        return "tilføjet"


def _backup(backup_dir: Path, config: dict) -> None:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (backup_dir / f"cloudflare-tunnel-config-{stamp}.json").write_text(json.dumps(config, indent=2), encoding="utf-8")


def publish_domain(domain: str, config: CloudflareConfig, *, backup_dir: Path | None = None,
                   transport: Transport | None = None) -> list[str]:
    """Makes the apex domain and its www name reach the public website server. Returns Danish status lines."""
    client = CloudflareClient(config, transport)
    names = [domain, f"www.{domain}"]
    zone = client.zone_id(domain)
    lines = [f"Tunnel-regel: {client.ensure_ingress(names, backup_dir)}"]
    lines += [f"DNS {name}: {client.ensure_cname(zone, name)}" for name in names]
    return lines


def status(env: Mapping[str, str] | None = None, backup_dir: Path | None = None) -> str:
    """Dashboard text for the Cloudflare connection (no network call)."""
    return "Tilsluttet" if CloudflareConfig.from_env(env, backup_dir) else "Ikke tilsluttet"
