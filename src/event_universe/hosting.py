"""Publishes a site's domain through Cloudflare: a proxied DNS CNAME to the Tunnel and a public-hostname rule in the
Tunnel's ingress that sends the domain to the public website server. The Control Center gets its own hostname only
through ``publish_control_center``, and only behind Cloudflare Access.

Credentials are read from environment variables at the moment of use and are never stored, logged or returned.
Every call is idempotent, so a repeated activation changes nothing that is already correct."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

API = "https://api.cloudflare.com/client/v4"
PUBLIC_SERVICE = "http://127.0.0.1:8800"
ENV_TOKEN, ENV_ACCOUNT, ENV_TUNNEL = ("EVENT_UNIVERSE_CF_API_TOKEN", "EVENT_UNIVERSE_CF_ACCOUNT_ID",
                                      "EVENT_UNIVERSE_CF_TUNNEL_ID")
TUNNEL_NAME = "event-universe"
# Remote access to the Control Center: its own hostname through the same tunnel, behind Cloudflare Access.
ENV_ADMIN = "EVENT_UNIVERSE_ADMIN_HOST"
CONTROL_CENTER_SERVICE = "http://127.0.0.1:8765"
ACCESS_APP_NAME = "Event Universe Control Center"
CONNECTOR_URL = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
_SCRIPT_PREFIX = "event-universe-cloudflared-"


def settings_file(backup_dir: Path | None = None) -> Path:
    """Where the setup wizard keeps the Cloudflare values (environment variables always take precedence)."""
    return backup_dir / ".env.cloudflare" if backup_dir else Path.home() / ".event-universe" / ".env.cloudflare"


def _load_dotenv(path: Path | None = None) -> dict[str, str]:
    """Load .env.cloudflare if it exists (for backup_dir or home)."""
    path = path or settings_file()
    if not path.exists():
        return {}
    vars = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            vars[key.strip()] = value.strip()
    return vars


def current_values(env: Mapping[str, str] | None = None, backup_dir: Path | None = None) -> dict[str, str]:
    """token, account_id and tunnel_id as far as they are known (each may be empty)."""
    env = os.environ if env is None else env
    saved = _load_dotenv(settings_file(backup_dir))
    return {key: (env.get(name) or saved.get(name) or "").strip()
            for key, name in (("token", ENV_TOKEN), ("account_id", ENV_ACCOUNT), ("tunnel_id", ENV_TUNNEL))}


def save_values(backup_dir: Path | None = None, **values: str | None) -> Path:
    """Merge values (token, account_id, tunnel_id, admin_host) into the settings file; None keeps, "" removes."""
    names = {"token": ENV_TOKEN, "account_id": ENV_ACCOUNT, "tunnel_id": ENV_TUNNEL, "admin_host": ENV_ADMIN}
    path = settings_file(backup_dir)
    data = _load_dotenv(path)
    for key, value in values.items():
        if value is None:
            continue
        if any(c in value for c in "\r\n="):
            raise HostingError("ugyldigt tegn i værdien")
        if value:
            data[names[key]] = value
        else:
            data.pop(names[key], None)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{k}={v}\n" for k, v in data.items()), encoding="utf-8")
    return path


def forget_values(backup_dir: Path | None = None) -> bool:
    path = settings_file(backup_dir)
    if path.exists():
        path.unlink()
        return True
    return False


class HostingError(ValueError):
    pass


class CloudflareConfig:
    def __init__(self, token: str, account_id: str, tunnel_id: str, public_service: str = PUBLIC_SERVICE) -> None:
        self.token, self.account_id, self.tunnel_id = token, account_id, tunnel_id
        self.public_service = public_service

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, backup_dir: Path | None = None) -> "CloudflareConfig | None":
        # Environment variables first, then the settings file written by the setup wizard.
        values = current_values(env, backup_dir)
        return cls(values["token"], values["account_id"], values["tunnel_id"]) if all(values.values()) else None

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

    def ensure_cname(self, zone_id: str, name: str, *, replace: bool = False, backup_dir: Path | None = None) -> str:
        """Point ``name`` at the tunnel. Address records (A/AAAA) of an old host block that; with ``replace`` they
        are saved to a backup file and deleted (moving a live domain), otherwise nothing is changed and the reason
        is reported."""
        target = self.config.tunnel_target
        addresses = [r for r in (self.call("GET", f"/zones/{zone_id}/dns_records?" + urlencode({"name": name}))
                                 or []) if r.get("type") in ("A", "AAAA")]
        moved = ""
        if addresses:
            if not replace:
                where = ", ".join(r.get("content", "") for r in addresses)
                raise HostingError(f"{name} peger i dag på en anden server ({where}). Flyt domænet med ‘Gå live’-"
                                   "guiden, når sitet er klar.")
            if backup_dir is not None:
                _backup_records(backup_dir, name, addresses)
            for record in addresses:
                self.call("DELETE", f"/zones/{zone_id}/dns_records/{record['id']}")
            moved = f" (flyttet fra {', '.join(r.get('content', '') for r in addresses)})"
        found = [r for r in (self.call("GET", f"/zones/{zone_id}/dns_records?" + urlencode(
            {"type": "CNAME", "name": name})) or []) if r.get("type", "CNAME") == "CNAME"]
        body = {"type": "CNAME", "name": name, "content": target, "proxied": True, "ttl": 1}
        if not found:
            self.call("POST", f"/zones/{zone_id}/dns_records", body)
            return "oprettet" + moved
        record = found[0]
        if record.get("content") == target and record.get("proxied") is True:
            return "uændret" + moved
        if not replace and record.get("content") and not str(record.get("content")).endswith(".cfargotunnel.com"):
            raise HostingError(f"{name} peger i dag på {record.get('content')}. Flyt domænet med ‘Gå live’-guiden, "
                               "når sitet er klar.")
        if replace and backup_dir is not None:
            _backup_records(backup_dir, name, [record])
        self.call("PUT", f"/zones/{zone_id}/dns_records/{record['id']}", body)
        return "rettet" + moved

    def ensure_ingress(self, hostnames: list[str], backup_dir: Path | None = None, service: str | None = None) -> str:
        """Adds one rule per hostname before the catch-all. Existing rules (for example the Control Center) are kept
        as they are; a hostname that already points somewhere else is reported instead of overwritten."""
        service = service or self.config.public_service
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
                if existing[0].get("service") != service:
                    raise HostingError(f"{host} er allerede sat op i Tunnel med en anden service og er ikke ændret.")
                continue
            rules.append({"hostname": host, "service": service})
            changed = True
        if not changed:
            return "uændret"
        if backup_dir is not None:
            _backup(backup_dir, config)
        config["ingress"] = rules + [catch_all]
        self.call("PUT", path, {"config": config})
        return "tilføjet"


    def ensure_access(self, hostname: str, emails: list[str]) -> str:
        """A Cloudflare Access application in front of ``hostname`` that lets only the given e-mail addresses in
        (one-time code by e-mail). Existing applications are kept; the owner's addresses are added to them."""
        base = f"/accounts/{self.config.account_id}/access/apps"
        apps = self.call("GET", base) or []
        app = next((a for a in apps if str(a.get("domain", "")).split("/")[0] == hostname), None)
        include = [{"email": {"email": e}} for e in emails]
        if app is None:
            app = self.call("POST", base, {"name": ACCESS_APP_NAME, "domain": hostname, "type": "self_hosted",
                                           "session_duration": "24h", "app_launcher_visible": False})
            state = "oprettet"
        else:
            state = "fandtes"
        policies = self.call("GET", f"{base}/{app['id']}/policies") or []
        allow = [p for p in policies if p.get("decision") == "allow"]
        if not allow:
            self.call("POST", f"{base}/{app['id']}/policies", {"name": "Ejeren", "decision": "allow",
                                                                "include": include, "precedence": 1})
            return f"{state}, kun {', '.join(emails)} har adgang"
        return f"{state} (adgangsreglerne i Cloudflare er bevaret)"

    def access_protects(self, hostname: str) -> bool:
        apps = self.call("GET", f"/accounts/{self.config.account_id}/access/apps") or []
        app = next((a for a in apps if str(a.get("domain", "")).split("/")[0] == hostname), None)
        if app is None:
            return False
        policies = self.call("GET", f"/accounts/{self.config.account_id}/access/apps/{app['id']}/policies") or []
        return any(p.get("decision") == "allow" and p.get("include") for p in policies)


def admin_host(env: Mapping[str, str] | None = None, backup_dir: Path | None = None) -> str:
    env = os.environ if env is None else env
    return (env.get(ENV_ADMIN) or _load_dotenv(settings_file(backup_dir)).get(ENV_ADMIN) or "").strip()


EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.IGNORECASE)
HOSTNAME = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$")


def publish_control_center(hostname: str, emails: list[str], config: CloudflareConfig, *,
                           backup_dir: Path | None = None, transport: Transport | None = None) -> list[str]:
    """Makes the Control Center reachable at ``hostname`` (e.g. admin.eventcph.dk). Cloudflare Access is set up and
    verified first; only then do the tunnel rule and the DNS name follow, so the page is never public."""
    hostname = hostname.strip().lower().rstrip(".")
    emails = [e.strip().lower() for e in emails if e.strip()]
    if not HOSTNAME.match(hostname) or hostname.count(".") < 2:
        raise HostingError("Skriv et underdomæne af et af dine domæner, fx admin.eventcph.dk.")
    if not emails or not all(EMAIL.match(e) for e in emails):
        raise HostingError("Skriv den e-mailadresse, der må logge ind (flere adskilles med komma).")
    client = CloudflareClient(config, transport)
    zone = client.zone_id(hostname)
    try:
        lines = [f"Cloudflare Access: {client.ensure_access(hostname, emails)}"]
    except HostingError as exc:
        raise HostingError(f"Adgangsbeskyttelsen kunne ikke oprettes ({exc}). API-tokenet skal også have "
                           "rettigheden ‘Access: Apps and Policies – Edit’, og Zero Trust skal være slået til én gang "
                           "(one.dash.cloudflare.com → vælg et teamnavn og gratis-planen). Intet er gjort offentligt."
                           ) from None
    if not client.access_protects(hostname):
        raise HostingError("Cloudflare Access beskytter ikke adressen endnu; intet er gjort offentligt.")
    lines.append(f"Tunnel-regel: {client.ensure_ingress([hostname], backup_dir, service=CONTROL_CENTER_SERVICE)}")
    lines.append(f"DNS {hostname}: {client.ensure_cname(zone, hostname, backup_dir=backup_dir)}")
    save_values(backup_dir, admin_host=hostname)
    return lines


def _backup(backup_dir: Path, config: dict) -> None:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (backup_dir / f"cloudflare-tunnel-config-{stamp}.json").write_text(json.dumps(config, indent=2), encoding="utf-8")


def _backup_records(backup_dir: Path, name: str, records: list[dict]) -> None:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path, n = backup_dir / f"cloudflare-dns-{name}-{stamp}.json", 1
    while path.exists():
        n += 1
        path = backup_dir / f"cloudflare-dns-{name}-{stamp}-{n}.json"
    path.write_text(json.dumps(records, indent=2), encoding="utf-8")


def publish_domain(domain: str, config: CloudflareConfig, *, backup_dir: Path | None = None,
                   transport: Transport | None = None, replace: bool = False) -> list[str]:
    """Makes the apex domain and its www name reach the public website server. Returns Danish status lines.
    ``replace`` moves a domain that points at another host today (its old records are backed up first)."""
    client = CloudflareClient(config, transport)
    names = [domain, f"www.{domain}"]
    zone = client.zone_id(domain)
    lines = [f"Tunnel-regel: {client.ensure_ingress(names, backup_dir)}"]
    lines += [f"DNS {name}: {client.ensure_cname(zone, name, replace=replace, backup_dir=backup_dir)}"
              for name in names]
    return lines


def status(env: Mapping[str, str] | None = None, backup_dir: Path | None = None) -> str:
    """Dashboard text for the Cloudflare connection (no network call)."""
    return "Tilsluttet" if CloudflareConfig.from_env(env, backup_dir) else "Ikke tilsluttet"


# -- setup wizard ------------------------------------------------------------------------------------------------

class CloudflareSetup:
    """The Cloudflare calls the setup wizard needs; only the API token has to be typed in, the rest is looked up."""

    def __init__(self, token: str, transport: Transport | None = None) -> None:
        self.client = CloudflareClient(CloudflareConfig(token, "", ""), transport)

    def accounts(self) -> list[dict]:
        found = self.client.call("GET", "/accounts?per_page=50") or []
        if not found:
            raise HostingError("API-nøglen virker, men har ikke adgang til nogen konto. Vælg din konto under "
                               "'Account Resources' når nøglen oprettes.")
        return [{"id": a["id"], "name": a.get("name") or a["id"]} for a in found]

    def tunnels(self, account_id: str) -> list[dict]:
        found = self.client.call("GET", f"/accounts/{quote(account_id)}/cfd_tunnel?is_deleted=false&per_page=100") or []
        return [{"id": t["id"], "name": t.get("name") or t["id"], "status": t.get("status") or "inactive",
                 "remote_config": bool(t.get("remote_config"))} for t in found]

    def tunnel(self, account_id: str, tunnel_id: str) -> dict:
        t = self.client.call("GET", f"/accounts/{quote(account_id)}/cfd_tunnel/{quote(tunnel_id)}") or {}
        return {"id": t.get("id", tunnel_id), "name": t.get("name") or tunnel_id, "status": t.get("status") or "inactive",
                "remote_config": bool(t.get("remote_config"))}

    def create_tunnel(self, account_id: str, name: str = TUNNEL_NAME) -> dict:
        """A tunnel managed from Cloudflare (needed for the automatic hostname rules), with a free name."""
        taken = {t["name"] for t in self.tunnels(account_id)}
        candidate, n = name, 1
        while candidate in taken:
            n += 1
            candidate = f"{name}-{n}"
        t = self.client.call("POST", f"/accounts/{quote(account_id)}/cfd_tunnel",
                             {"name": candidate, "config_src": "cloudflare"})
        return {"id": t["id"], "name": t.get("name") or candidate, "status": t.get("status") or "inactive",
                "remote_config": True}

    def tunnel_token(self, account_id: str, tunnel_id: str) -> str:
        token = self.client.call("GET", f"/accounts/{quote(account_id)}/cfd_tunnel/{quote(tunnel_id)}/token")
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9+/=_-]{20,}", token):
            raise HostingError("Cloudflare returnerede ikke en brugbar tunnel-nøgle.")
        return token

    def zones(self, account_id: str) -> list[dict]:
        found = self.client.call("GET", "/zones?" + urlencode({"account.id": account_id, "per_page": 50})) or []
        return [{"name": z["name"], "status": z.get("status") or "", "name_servers": z.get("name_servers") or []}
                for z in found]


def zone_for(domain: str, zones: list[dict]) -> dict | None:
    """The zone that contains the domain (longest matching suffix), if the account has it."""
    labels = domain.lower().split(".")
    by_name = {z["name"].lower(): z for z in zones}
    return next((by_name[".".join(labels[i:])] for i in range(len(labels) - 1) if ".".join(labels[i:]) in by_name),
                None)


def connector_script(tunnel_token: str) -> str:
    """PowerShell (run as administrator) that installs cloudflared as a Windows service for the tunnel. It refuses
    to replace an existing cloudflared service, which may be serving another tunnel."""
    if not re.fullmatch(r"[A-Za-z0-9+/=_-]{20,}", tunnel_token):
        raise HostingError("ugyldig tunnel-nøgle")
    return "\r\n".join([
        "$ErrorActionPreference = 'Continue'",
        "Write-Host 'Event Universe - Cloudflare-forbindelse' -ForegroundColor Cyan",
        "try {",
        "  if (Get-Service -Name cloudflared -ErrorAction SilentlyContinue) {",
        "    Write-Host 'Der koerer allerede en cloudflared-tjeneste paa denne PC. Den er ikke aendret.' -ForegroundColor Yellow",
        "    Write-Host 'Vaelg den tunnel, den koerer, i guiden - eller fjern den foerst med: cloudflared service uninstall'",
        "    return",
        "  }",
        "  $exe = $null",
        "  $found = Get-Command cloudflared -ErrorAction SilentlyContinue",
        "  if ($found) { $exe = $found.Source }",
        "  foreach ($p in @(\"$env:ProgramFiles\\cloudflared\\cloudflared.exe\", \"${env:ProgramFiles(x86)}\\cloudflared\\cloudflared.exe\")) {",
        "    if (-not $exe -and (Test-Path $p)) { $exe = $p }",
        "  }",
        "  if (-not $exe) {",
        "    $exe = \"$env:ProgramFiles\\cloudflared\\cloudflared.exe\"",
        "    New-Item -ItemType Directory -Force -Path (Split-Path $exe) | Out-Null",
        "    Write-Host 'Henter cloudflared ...'",
        "    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12",
        f"    Invoke-WebRequest -Uri '{CONNECTOR_URL}' -OutFile $exe -UseBasicParsing",
        "  }",
        f"  & $exe service install '{tunnel_token}'",
        "  if ($LASTEXITCODE -eq 0) {",
        "    Write-Host 'OK - forbindelsen er installeret og starter automatisk med Windows.' -ForegroundColor Green",
        "    Write-Host 'Gaa tilbage til Event Universe i browseren og klik \"Tjek igen\". Du kan lukke dette vindue.'",
        "  } else { Write-Host \"FEJL: cloudflared afsluttede med kode $LASTEXITCODE\" -ForegroundColor Red }",
        "} catch { Write-Host \"FEJL: $_\" -ForegroundColor Red }",
        "finally { Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue }",
        "",
    ])


def install_connector(tunnel_token: str, launch: Callable[[list[str]], Any] | None = None) -> Path:
    """Writes the connector script to a private temporary file (it deletes itself) and opens it in an elevated
    PowerShell window; Windows asks the person at the PC for permission. Returns the script path."""
    script = connector_script(tunnel_token)
    folder = Path(tempfile.gettempdir())
    for stale in folder.glob(_SCRIPT_PREFIX + "*.ps1"):  # left behind when the permission prompt was declined
        stale.unlink(missing_ok=True)
    handle, name = tempfile.mkstemp(prefix=_SCRIPT_PREFIX, suffix=".ps1")
    with os.fdopen(handle, "w", encoding="utf-8-sig", newline="") as out:
        out.write(script)
    path = Path(name)
    quoted = str(path).replace("'", "''")
    command = ["powershell", "-NoProfile", "-Command",
               "Start-Process powershell -Verb RunAs -ArgumentList "
               f"'-NoProfile','-ExecutionPolicy','Bypass','-NoExit','-File','\"{quoted}\"'"]
    (launch or subprocess.Popen)(command)
    return path
