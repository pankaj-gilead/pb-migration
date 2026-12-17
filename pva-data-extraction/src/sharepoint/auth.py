"""Certificate-based app authentication using the Windows Certificate Store.

Adapted from the validated sharepoint-access-validator implementation
(windows_cert_validator.py + windows_cert_signer.ps1):

1. PowerShell signs a short-lived client assertion with the installed
   certificate's private key (the key is never exported).
2. Python exchanges the assertion for an OAuth access token.

Tokens are cached per scope and refreshed shortly before expiry.
No client secrets, passwords, or PFX files are used.
"""

import subprocess
import time
from pathlib import Path

import requests

SIGNER_SCRIPT = Path(__file__).resolve().parent / "windows_cert_signer.ps1"
TOKEN_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
EXPIRY_MARGIN_SECONDS = 300


class AuthenticationError(Exception):
    """Raised when a token cannot be acquired. Messages never contain secrets."""


class WindowsCertificateTokenProvider:
    def __init__(self, tenant_id, client_id, thumbprint,
                 store_path=r"Cert:\CurrentUser\My", signer_script=SIGNER_SCRIPT,
                 http=None, runner=subprocess.run, clock=time.time):
        missing = [name for name, value in (
            ("tenant_id", tenant_id), ("client_id", client_id), ("thumbprint", thumbprint)
        ) if not value]
        if missing:
            raise AuthenticationError(f"Missing authentication setting(s): {', '.join(missing)}")
        self.tenant_id = tenant_id
        self.client_id = client_id
        self.thumbprint = thumbprint
        self.store_path = store_path
        self.signer_script = Path(signer_script)
        self.http = http or requests
        self.runner = runner
        self.clock = clock
        self._cache = {}

    def _signed_assertion(self):
        command = [
            "powershell.exe", "-NoProfile", "-NonInteractive",
            "-ExecutionPolicy", "Bypass", "-File", str(self.signer_script),
            "-ClientId", self.client_id, "-TenantId", self.tenant_id,
            "-Thumbprint", self.thumbprint, "-StorePath", self.store_path,
        ]
        try:
            completed = self.runner(command, capture_output=True, text=True, timeout=45, check=True)
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or "").strip().splitlines()
            raise AuthenticationError(
                "Certificate signing failed (certificate missing or private key unusable): "
                + (detail[0][:200] if detail else "no details")
            ) from None
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise AuthenticationError(f"Could not run certificate signer: {type(exc).__name__}") from None

        assertion = (completed.stdout or "").strip()
        if assertion.count(".") != 2:
            raise AuthenticationError("Certificate signer returned an invalid assertion")
        return assertion

    def get_token(self, scope):
        """Return a cached or new access token for one scope."""
        cached = self._cache.get(scope)
        if cached and cached["expires_at"] - EXPIRY_MARGIN_SECONDS > self.clock():
            return cached["access_token"]

        try:
            response = self.http.post(
                TOKEN_URL.format(tenant=self.tenant_id),
                data={
                    "client_id": self.client_id,
                    "scope": scope,
                    "grant_type": "client_credentials",
                    "client_assertion_type": ASSERTION_TYPE,
                    "client_assertion": self._signed_assertion(),
                },
                timeout=30,
            )
        except requests.RequestException as exc:
            raise AuthenticationError(f"Token request failed: {type(exc).__name__}") from None

        try:
            payload = response.json()
        except ValueError:
            raise AuthenticationError(f"Token endpoint returned invalid JSON (HTTP {response.status_code})") from None

        token = payload.get("access_token")
        if not token:
            description = str(payload.get("error_description") or payload.get("error") or "unknown error")
            raise AuthenticationError(f"Token request rejected: {description.splitlines()[0][:300]}")

        self._cache[scope] = {
            "access_token": token,
            "expires_at": self.clock() + int(payload.get("expires_in", 3599)),
        }
        return token

    def invalidate(self, scope):
        self._cache.pop(scope, None)

    @classmethod
    def from_settings(cls):
        from config import settings
        return cls(
            tenant_id=settings.SHAREPOINT_TENANT_ID,
            client_id=settings.SHAREPOINT_CLIENT_ID,
            thumbprint=settings.SHAREPOINT_CERT_THUMBPRINT,
            store_path=settings.SHAREPOINT_CERT_STORE,
        )
