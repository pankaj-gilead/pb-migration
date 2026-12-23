"""SharePoint settings read from the project's existing .env file.

Reuses the variable names already defined there (TENANT_ID, CLIENT_ID,
CERT_PFX_PATH, CERT_PASSWORD, PVA_SHAREPOINT_SITE_URL, PVA_SHAREPOINT_LIBRARY,
PVA_DOCUMENT_REGISTER). Values set in the process environment take precedence.
Secrets are never written to os.environ, logged or included in repr().
"""

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from config.settings import PROJECT_ROOT

ENV_FILE = PROJECT_ROOT / ".env"

REQUIRED_SETTINGS = (
    "TENANT_ID",
    "CLIENT_ID",
    "PVA_SHAREPOINT_SITE_URL",
    "PVA_SHAREPOINT_LIBRARY",
)
# SharePoint Online REST accepts app-only tokens only from certificate
# credentials; client-secret tokens are rejected ("Unsupported app only token").
CERTIFICATE_SETTINGS = ("CERT_PFX_PATH", "CERT_PASSWORD")
SECRET_SETTINGS = frozenset({
    "CLIENT_SECRET", "CERT_PASSWORD", "SERVICE_ACCOUNT_PASSWORD",
})

_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$")


class SharePointConfigError(RuntimeError):
    """Configuration is incomplete. Messages name variables, never values."""


def read_env_file(path=ENV_FILE):
    """Parse KEY=VALUE lines without modifying os.environ."""
    values = {}
    path = Path(path)
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = _LINE.match(line)
        if not match:
            continue
        key, value = match.groups()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            quote = value[0]
            value = value[1:-1]
            if quote == '"':
                value = value.replace("\\\\", "\\")
        else:
            value = re.sub(r"\s+#.*$", "", value)
        values[key] = value
    return values


@dataclass(frozen=True)
class SharePointConfig:
    tenant_id: str
    client_id: str
    site_url: str
    library: str
    cert_pfx_path: str = ""
    cert_password: str = field(default="", repr=False)
    client_secret: str = field(default="", repr=False)
    document_register: str = ""

    @property
    def host(self):
        return re.sub(r"^https?://", "", self.site_url).split("/", 1)[0]

    @property
    def auth_method(self):
        if self.cert_pfx_path and self.cert_password:
            return "certificate"
        if self.client_secret:
            return "client_secret"
        return "none"


def _lookup(name, env_values):
    value = os.environ.get(name)
    if value is None:
        value = env_values.get(name, "")
    return value.strip()


def load_sharepoint_config(env_file=ENV_FILE):
    env_values = read_env_file(env_file)
    get = lambda name: _lookup(name, env_values)  # noqa: E731
    return SharePointConfig(
        tenant_id=get("TENANT_ID"),
        client_id=get("CLIENT_ID"),
        site_url=get("PVA_SHAREPOINT_SITE_URL").rstrip("/"),
        library=get("PVA_SHAREPOINT_LIBRARY"),
        cert_pfx_path=get("CERT_PFX_PATH"),
        cert_password=get("CERT_PASSWORD"),
        client_secret=get("CLIENT_SECRET"),
        document_register=get("PVA_DOCUMENT_REGISTER"),
    )


def missing_settings(config):
    """Names of required settings that are empty (names only, no values)."""
    mapping = {
        "TENANT_ID": config.tenant_id,
        "CLIENT_ID": config.client_id,
        "PVA_SHAREPOINT_SITE_URL": config.site_url,
        "PVA_SHAREPOINT_LIBRARY": config.library,
        "CERT_PFX_PATH": config.cert_pfx_path,
        "CERT_PASSWORD": config.cert_password,
    }
    return [name for name in REQUIRED_SETTINGS + CERTIFICATE_SETTINGS if not mapping[name]]


def describe_configuration(config):
    """Non-sensitive summary: which variable names are set and how auth works."""
    configured = {
        "TENANT_ID": bool(config.tenant_id),
        "CLIENT_ID": bool(config.client_id),
        "CLIENT_SECRET": bool(config.client_secret),
        "CERT_PFX_PATH": bool(config.cert_pfx_path),
        "CERT_PASSWORD": bool(config.cert_password),
        "PVA_SHAREPOINT_SITE_URL": bool(config.site_url),
        "PVA_SHAREPOINT_LIBRARY": bool(config.library),
        "PVA_DOCUMENT_REGISTER": bool(config.document_register),
    }
    return {
        "variables_set": [name for name, present in configured.items() if present],
        "variables_missing": missing_settings(config),
        "auth_method": config.auth_method,
        "certificate_file_found": bool(config.cert_pfx_path) and Path(config.cert_pfx_path).is_file(),
        "document_register_found": bool(config.document_register) and Path(config.document_register).is_file(),
    }


def require_complete(config):
    missing = missing_settings(config)
    if missing:
        raise SharePointConfigError(
            "SharePoint configuration incomplete; set these .env variables: "
            + ", ".join(missing)
        )
    if not Path(config.cert_pfx_path).is_file():
        raise SharePointConfigError("CERT_PFX_PATH does not point to an existing certificate file")
    return config
