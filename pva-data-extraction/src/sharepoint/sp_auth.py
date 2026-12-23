"""Azure AD app-only tokens for SharePoint Online using the configured certificate.

Uses the OAuth 2.0 client-credentials flow with a signed JWT client assertion
(CERT_PFX_PATH / CERT_PASSWORD). Tokens are cached in memory only and are
never logged or written to disk.
"""

import base64
import json
import threading
import time
import uuid

import requests

TOKEN_REFRESH_MARGIN_SECONDS = 300


class SharePointAuthError(RuntimeError):
    """Authentication failed. Messages never contain secrets or tokens."""


def _b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class CertificateTokenProvider:
    def __init__(self, config, session=None, clock=time.time):
        self._config = config
        self._session = session or requests.Session()
        self._clock = clock
        self._lock = threading.Lock()
        self._token = None
        self._expires_at = 0.0
        self._key = None
        self._thumbprint = None

    @property
    def token_endpoint(self):
        return f"https://login.microsoftonline.com/{self._config.tenant_id}/oauth2/v2.0/token"

    @property
    def scope(self):
        return f"https://{self._config.host}/.default"

    def _load_certificate(self):
        if self._key is not None:
            return
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.serialization import pkcs12

        try:
            with open(self._config.cert_pfx_path, "rb") as handle:
                key, certificate, _ = pkcs12.load_key_and_certificates(
                    handle.read(), self._config.cert_password.encode("utf-8")
                )
        except (OSError, ValueError) as exc:
            raise SharePointAuthError(
                f"Unable to load the certificate from CERT_PFX_PATH ({type(exc).__name__})"
            ) from None
        if key is None or certificate is None:
            raise SharePointAuthError("CERT_PFX_PATH does not contain a private key and certificate")
        self._key = key
        self._thumbprint = _b64url(certificate.fingerprint(hashes.SHA1()))

    def _client_assertion(self):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding

        now = int(self._clock())
        header = {"alg": "RS256", "typ": "JWT", "x5t": self._thumbprint}
        payload = {
            "aud": self.token_endpoint,
            "iss": self._config.client_id,
            "sub": self._config.client_id,
            "jti": str(uuid.uuid4()),
            "nbf": now,
            "exp": now + 600,
        }
        signing_input = (
            _b64url(json.dumps(header).encode()) + "." + _b64url(json.dumps(payload).encode())
        )
        signature = self._key.sign(signing_input.encode(), padding.PKCS1v15(), hashes.SHA256())
        return signing_input + "." + _b64url(signature)

    def get_token(self):
        with self._lock:
            if self._token and self._clock() < self._expires_at - TOKEN_REFRESH_MARGIN_SECONDS:
                return self._token
            self._load_certificate()
            try:
                response = self._session.post(
                    self.token_endpoint,
                    data={
                        "grant_type": "client_credentials",
                        "client_id": self._config.client_id,
                        "scope": self.scope,
                        "client_assertion_type": (
                            "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
                        ),
                        "client_assertion": self._client_assertion(),
                    },
                    timeout=30,
                )
            except requests.RequestException as exc:
                raise SharePointAuthError(
                    f"Token request failed: {type(exc).__name__}"
                ) from None
            if response.status_code != 200:
                try:
                    error = response.json().get("error", "unknown_error")
                except ValueError:
                    error = "unknown_error"
                raise SharePointAuthError(
                    f"Token request rejected (HTTP {response.status_code}, {error})"
                )
            body = response.json()
            self._token = body["access_token"]
            self._expires_at = self._clock() + int(body.get("expires_in", 3599))
            return self._token

    def invalidate(self):
        with self._lock:
            self._token = None
            self._expires_at = 0.0
