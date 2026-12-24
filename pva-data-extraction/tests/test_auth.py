# pylint: disable=unused-argument  # fakes accept the same arguments as the objects they replace
import subprocess

import pytest

from src.sharepoint.auth import AuthenticationError, WindowsCertificateTokenProvider

ASSERTION = "header.payload.signature"


class Completed:
    def __init__(self, stdout):
        self.stdout = stdout


class TokenHttp:
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.posts = []

    def post(self, url, data=None, timeout=None):
        self.posts.append(data)
        payload = self.payloads.pop(0)

        class Response:
            status_code = 200

            def __init__(self, body):
                self.body = body

            def json(self):
                return self.body
        return Response(payload)


def provider(http, runner=None, clock=lambda: 1000.0):
    return WindowsCertificateTokenProvider(
        "tenant", "client", "THUMB", http=http,
        runner=runner or (lambda *a, **k: Completed(ASSERTION + "\n")), clock=clock)


def test_token_acquired_with_signed_assertion_and_no_secret():
    http = TokenHttp([{"access_token": "abc", "expires_in": 3600}])
    assert provider(http).get_token("https://x.sharepoint.com/.default") == "abc"
    sent = http.posts[0]
    assert sent["client_assertion"] == ASSERTION
    assert sent["grant_type"] == "client_credentials"
    assert "client_secret" not in sent


def test_token_cached_until_near_expiry_then_refreshed():
    now = [1000.0]
    http = TokenHttp([{"access_token": "first", "expires_in": 3600},
                      {"access_token": "second", "expires_in": 3600}])
    p = provider(http, clock=lambda: now[0])
    assert p.get_token("s") == "first"
    now[0] += 3000  # still more than 5 minutes left
    assert p.get_token("s") == "first"
    now[0] += 400   # inside the expiry margin
    assert p.get_token("s") == "second"
    assert len(http.posts) == 2


def test_invalidate_forces_new_token():
    http = TokenHttp([{"access_token": "a"}, {"access_token": "b"}])
    p = provider(http)
    p.get_token("s")
    p.invalidate("s")
    assert p.get_token("s") == "b"


def test_missing_certificate_or_unusable_private_key_reports_auth_error():
    def failing_runner(*args, **kwargs):
        raise subprocess.CalledProcessError(1, "powershell", stderr="Certificate private key unavailable.\nat line")

    with pytest.raises(AuthenticationError, match="private key unavailable"):
        provider(TokenHttp([]), runner=failing_runner).get_token("s")


def test_invalid_assertion_rejected():
    with pytest.raises(AuthenticationError, match="invalid assertion"):
        provider(TokenHttp([]), runner=lambda *a, **k: Completed("not-a-jwt")).get_token("s")


def test_token_endpoint_rejection_is_reported():
    http = TokenHttp([{"error": "invalid_client", "error_description": "AADSTS700027: bad cert\ntrace"}])
    with pytest.raises(AuthenticationError, match="AADSTS700027"):
        provider(http).get_token("s")


def test_missing_settings_rejected():
    with pytest.raises(AuthenticationError, match="thumbprint"):
        WindowsCertificateTokenProvider("tenant", "client", "")
