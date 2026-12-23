"""Sign-in for the MCP clients that cannot send a fixed key: OAuth 2.1, with ``MCP_API_KEY`` as the only password.

The client registers itself, sends the person to :data:`SIGN_IN_PATH`, and gets tokens once they type the key. The MCP
SDK serves the OAuth endpoints and checks PKCE; this file decides who gets in. Nothing is stored: registrations,
codes and tokens are signed with the key (see :mod:`access`), so they survive a restart, strangers who register
fill no disk, and changing the key signs everyone out.
"""

from __future__ import annotations

import hashlib
import html
import hmac
import time
import uuid
from typing import Dict, List, Optional
from urllib.parse import urlsplit

from mcp.server.auth.provider import (
    AccessToken, AuthorizationCode, AuthorizationParams, AuthorizeError, OAuthAuthorizationServerProvider,
    RefreshToken, RegistrationError, TokenError, construct_redirect_uri,
)
from mcp.server.auth.routes import create_auth_routes, create_protected_resource_routes
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.routing import Route

from app.connector import access

SIGN_IN_PATH = "/sign-in"
REQUEST_SECONDS = 10 * 60
CODE_SECONDS = 2 * 60
ACCESS_SECONDS = 3600
#: Counted from the last use: a client that stays in use stays signed in.
REFRESH_SECONDS = 30 * 24 * 3600

#: A registration travels inside its own ``client_id``, so it has to stay small.
MAX_REDIRECTS, MAX_REGISTRATION = 5, 1500


def _short(client_id: str) -> str:
    return hashlib.sha256(client_id.encode()).hexdigest()[:32]


def _redirect_is_safe(uri: str) -> bool:
    """``https``, this computer, or a desktop app's own scheme (``some-app://``)."""
    parts = urlsplit(uri)
    if parts.fragment:
        return False
    if parts.scheme == "http":
        return parts.hostname in ("localhost", "127.0.0.1", "::1")
    return bool(parts.netloc) and parts.scheme not in ("javascript", "data", "vbscript", "file", "blob")


class Provider(OAuthAuthorizationServerProvider[AuthorizationCode, RefreshToken, AccessToken]):
    def __init__(self) -> None:
        self._used: Dict[str, float] = {}  # codes already exchanged -> when they expire

    # A registration is its client_id; a secret, if the client wants one, is derived from it.

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        redirects = [str(uri) for uri in client_info.redirect_uris or []]
        if not redirects or len(redirects) > MAX_REDIRECTS or not all(map(_redirect_is_safe, redirects)):
            raise RegistrationError("invalid_redirect_uri", "Use https, a loopback address or an app's own scheme.")
        client_id = access.seal("client", {
            "redirects": redirects, "name": (client_info.client_name or "")[:80],
            "method": client_info.token_endpoint_auth_method, "scope": client_info.scope})
        if len(client_id) > MAX_REGISTRATION:
            raise RegistrationError("invalid_client_metadata", "The registration is too long.")
        client_info.client_id = client_id
        if client_info.client_secret:
            client_info.client_secret = access.sign("client-secret", client_id)

    async def get_client(self, client_id: str) -> Optional[OAuthClientInformationFull]:
        data = access.unseal("client", client_id)
        if data is None:
            return None
        return OAuthClientInformationFull(
            client_id=client_id, redirect_uris=data["redirects"], client_name=data["name"] or None,
            token_endpoint_auth_method=data["method"], scope=data["scope"],
            client_secret=None if data["method"] == "none" else access.sign("client-secret", client_id))

    # The person signs in between these two.

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if params.resource and params.resource.rstrip("/") not in (access.PUBLIC_URL, f"{access.PUBLIC_URL}/mcp"):
            raise AuthorizeError("invalid_target", "This server only signs in to its own /mcp.")
        request = access.seal("request", {
            "client": _short(client.client_id), "name": client.client_name, "params": params.model_dump(mode="json"),
        }, REQUEST_SECONDS)
        return construct_redirect_uri(access.PUBLIC_URL + SIGN_IN_PATH, request=request)

    async def load_authorization_code(self, client: OAuthClientInformationFull,
                                      authorization_code: str) -> Optional[AuthorizationCode]:
        data = access.unseal("code", authorization_code)
        if data is None or data["client"] != _short(client.client_id):
            return None
        params = AuthorizationParams.model_validate(data["params"])
        return AuthorizationCode(
            code=authorization_code, scopes=params.scopes or [], expires_at=data["expires"], client_id=client.client_id,
            code_challenge=params.code_challenge, redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly, resource=params.resource)

    async def exchange_authorization_code(self, client: OAuthClientInformationFull,
                                          authorization_code: AuthorizationCode) -> OAuthToken:
        now = time.time()
        self._used = {code: expires for code, expires in self._used.items() if expires > now}
        if authorization_code.code in self._used:
            raise TokenError("invalid_grant", "This code was already used.")
        self._used[authorization_code.code] = authorization_code.expires_at
        return self._tokens(client, authorization_code.scopes)

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> Optional[RefreshToken]:
        data = access.unseal("refresh", refresh_token)
        if data is None or data["client"] != _short(client.client_id):
            return None
        return RefreshToken(token=refresh_token, client_id=client.client_id, scopes=data["scopes"],
                            expires_at=int(data["expires"]))

    async def exchange_refresh_token(self, client: OAuthClientInformationFull, refresh_token: RefreshToken,
                                     scopes: List[str]) -> OAuthToken:
        return self._tokens(client, scopes)

    @staticmethod
    def _tokens(client: OAuthClientInformationFull, scopes: List[str]) -> OAuthToken:
        data = {"client": _short(client.client_id), "scopes": scopes}
        return OAuthToken(
            access_token=access.seal("access", data, ACCESS_SECONDS), expires_in=ACCESS_SECONDS,
            refresh_token=access.seal("refresh", data, REFRESH_SECONDS), scope=" ".join(scopes) or None)


# --- the page -------------------------------------------------------------------

_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark"><title>World Builder: sign in</title><style>
body {{ font: 16px/1.5 system-ui, sans-serif; margin: 0; padding: 24px; min-height: 100vh; box-sizing: border-box;
  display: grid; place-items: center; background: light-dark(#f5f4ed, #1f1e1d); color: light-dark(#141413, #faf9f5); }}
main {{ width: min(400px, 100%); }}
h1 {{ font-size: 22px; margin: 0 0 8px; }}
p {{ margin: 0 0 16px; overflow-wrap: anywhere; }}
label {{ display: block; font-weight: 600; margin-bottom: 6px; }}
input, button {{ font: inherit; width: 100%; box-sizing: border-box; min-height: 44px; border-radius: 8px; padding: 0 12px;
  border: 1px solid light-dark(#8a8880, #77756d); background: light-dark(#fff, #2b2a27); color: inherit; }}
button {{ margin-top: 12px; background: light-dark(#141413, #faf9f5); color: light-dark(#fff, #141413); cursor: pointer; }}
:focus-visible {{ outline: 2px solid light-dark(#3266ad, #80aadd); outline-offset: 2px; }}
.bad {{ color: light-dark(#8f2f2a, #ee8884); }}
</style></head><body><main>{body}</main></body></html>"""


def _page(body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(_PAGE.format(body=body), status, headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
                                   "frame-ancestors 'none'"})


async def sign_in(request: Request) -> Response:
    """Ask for the key, and send the person back to the client with a code."""
    form = await request.form() if request.method == "POST" else {}
    sealed = str(form.get("request") or request.query_params.get("request") or "")
    data = access.unseal("request", sealed)
    if data is None:
        return _page("<h1>This sign-in has expired</h1><p>Go back to your app and connect again.</p>", 400)
    redirect = data["params"]["redirect_uri"]
    wrong = ""
    if request.method == "POST":
        if access.is_key(str(form.get("key") or "").strip()):
            code = access.seal("code", {"client": data["client"], "params": data["params"], "id": uuid.uuid4().hex},
                               CODE_SECONDS)
            return RedirectResponse(construct_redirect_uri(
                redirect, code=code, state=data["params"]["state"], iss=access.PUBLIC_URL), 302,
                headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
        wrong = '<p class="bad" role="alert">That is not the key. Try again.</p>'
    # The name is whatever the client calls itself; where the access goes is what can be trusted.
    parts = urlsplit(redirect)
    where = parts.netloc if parts.scheme in ("http", "https") else f"{parts.scheme}://"
    name = html.escape(data["name"] or "An app")
    return _page(
        f"<h1>Connect to World Builder?</h1><p>{name} asks for access, and it goes to "
        f"<strong>{html.escape(where)}</strong>. It will be able to change your worlds and spend your API credits. "
        "Continue only if you started this yourself.</p>"
        f'{wrong}<form method="post" action="{SIGN_IN_PATH}">'
        f'<input type="hidden" name="request" value="{html.escape(sealed)}">'
        '<label for="key">Access key (MCP_API_KEY)</label>'
        '<input id="key" name="key" type="password" autocomplete="current-password" required autofocus>'
        "<button>Connect</button></form>", 403 if wrong else 200)


def routes() -> List[Route]:
    """The OAuth endpoints and the page; none without a key and a public address."""
    if not (access.API_KEY and access.PUBLIC_URL):
        return []
    # The settings keep the address as it is written. A bare AnyHttpUrl adds a slash, and then the issuer in the
    # metadata is not the one in the answer to a sign-in, which clients refuse.
    urls = AuthSettings(issuer_url=access.PUBLIC_URL, resource_server_url=f"{access.PUBLIC_URL}/mcp",
                        validate_token_resource=False)
    return [
        *create_auth_routes(Provider(), urls.issuer_url, client_registration_options=ClientRegistrationOptions(enabled=True)),
        *create_protected_resource_routes(urls.resource_server_url, [urls.issuer_url],
                                          resource_name="World Builder"),
        Route(SIGN_IN_PATH, sign_in, methods=["GET", "POST"]),
    ]
