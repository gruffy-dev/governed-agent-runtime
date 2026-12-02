from dataclasses import dataclass, field
from hmac import compare_digest
from secrets import token_urlsafe
from threading import Lock
from time import time

import requests
from authlib.integrations.base_client import OAuthError
from authlib.integrations.requests_client import OAuth2Session
from authlib.oidc.core import CodeIDToken
from flask import Flask, Response, current_app, redirect, request
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwk import KeySet
from pydantic import AnyHttpUrl

from .gui_configuration import GuiConfiguration


@dataclass(frozen=True)
class PendingSignIn:
    state: str = field(repr=False)
    nonce: str = field(repr=False)
    verifier: str = field(repr=False)
    metadata: dict = field(repr=False)
    deadline: float


@dataclass(frozen=True)
class SignedInSession:
    label: str | None = field(repr=False)
    logout_token: str = field(repr=False)
    tokens: dict = field(repr=False)
    deadline: float


class OidcSignIn:
    _pending_cookie = '__Host-mosaic-oidc-pending'
    _session_cookie = '__Host-mosaic-oidc-session'
    _pending_lifetime = 600
    _session_lifetime = 900
    _maximum_records = 1024

    def __init__(self, configuration: GuiConfiguration, ca_bundle: str | None) -> None:
        """
        Hold temporary sign-in attempts and sessions within the GUI worker.

        :param configuration Validated Single Sign-On settings.
        :param ca_bundle Optional PEM trust bundle for provider HTTPS requests.
        """
        self._configuration = configuration
        self._verify = ca_bundle or True
        self._pending: dict[str, PendingSignIn] = {}
        self._sessions: dict[str, SignedInSession] = {}
        self._lock = Lock()

    def register(self, server: Flask) -> None:
        """
        Add browser endpoints for Single Sign-On and local sign-out.

        :param server Flask application serving Dash.
        """
        server.add_url_rule('/auth/login', view_func=self.login)
        server.add_url_rule('/auth/callback', view_func=self.callback)
        server.add_url_rule('/auth/logout', view_func=self.logout, methods=['POST'])

    def current_session(self) -> SignedInSession | None:
        """
        Resolve the opaque browser cookie to a live server-side session.

        :return Active session for the current browser, if one exists.
        """
        session_id = request.cookies.get(self._session_cookie, '')
        with self._lock:
            session = self._sessions.get(session_id)
            if session and session.deadline > time():
                return session
            self._sessions.pop(session_id, None)
        return None

    def login(self) -> Response:
        """
        Create a short-lived browser-bound attempt and redirect to the provider.

        :return Provider redirect or a generic sign-in error.
        """
        try:
            pending = PendingSignIn(
                state=token_urlsafe(32),
                nonce=token_urlsafe(32),
                verifier=token_urlsafe(48),
                metadata=self._metadata(),
                deadline=time() + self._pending_lifetime,
            )
            with self._oauth_client() as client:
                url, _ = client.create_authorization_url(
                    pending.metadata['authorization_endpoint'], state=pending.state,
                    nonce=pending.nonce, code_verifier=pending.verifier,
                )
        except (requests.RequestException, ValueError, KeyError, TypeError) as error:
            current_app.logger.warning('Single Sign-On discovery failed (%s).', type(error).__name__)
            return self._failure(status=502)

        attempt_id = token_urlsafe(32)
        with self._lock:
            now = time()
            self._pending = {
                key: attempt for key, attempt in self._pending.items() if attempt.deadline > now
            }
            self._pending.pop(request.cookies.get(self._pending_cookie, ''), None)
            if len(self._pending) >= self._maximum_records:
                return self._failure(status=503)
            self._pending[attempt_id] = pending
        response = redirect(url)
        self._set_cookie(response, self._pending_cookie, attempt_id, self._pending_lifetime)
        return response

    def callback(self) -> Response:
        """
        Consume the matching attempt and establish a session after verifying the ID token.

        :return Redirect to the GUI or a generic sign-in error.
        """
        attempt_id = request.cookies.get(self._pending_cookie, '')
        returned_states = request.args.getlist('state')
        if len(returned_states) != 1 or not returned_states[0].isascii():
            return self._failure()
        with self._lock:
            pending = self._pending.get(attempt_id)
            if not pending or pending.deadline <= time() or not compare_digest(
                pending.state, returned_states[0]
            ):
                return self._failure()
            del self._pending[attempt_id]

        codes = request.args.getlist('code')
        if 'error' in request.args or len(codes) != 1 or not codes[0]:
            return self._failure(clear_pending=True)
        try:
            session = self._exchange(codes[0], request.args.get('iss'), pending)
        except (OAuthError, JoseError, requests.RequestException, ValueError, KeyError, TypeError) as error:
            current_app.logger.warning('Single Sign-On callback failed (%s).', type(error).__name__)
            return self._failure(clear_pending=True)

        session_id = token_urlsafe(32)
        with self._lock:
            now = time()
            self._sessions = {
                key: saved for key, saved in self._sessions.items() if saved.deadline > now
            }
            old_session_id = request.cookies.get(self._session_cookie, '')
            if old_session_id not in self._sessions and len(self._sessions) >= self._maximum_records:
                return self._failure(status=503, clear_pending=True)
            self._sessions.pop(old_session_id, None)
            self._sessions[session_id] = session
        response = redirect('/', code=303)
        response.delete_cookie(self._pending_cookie, secure=True, httponly=True, samesite='Lax')
        self._set_cookie(
            response, self._session_cookie, session_id, max(0, int(session.deadline - time()))
        )
        return response

    def logout(self) -> Response:
        """
        Verify the form token and end the local browser session.

        :return Redirect to sign-in, or a forbidden response for an invalid form token.
        """
        session_id = request.cookies.get(self._session_cookie, '')
        submitted = request.form.get('logout_token', '')
        with self._lock:
            session = self._sessions.get(session_id)
            if session and session.deadline > time() and (
                not submitted.isascii() or not compare_digest(session.logout_token, submitted)
            ):
                return Response('Unable to sign out.', status=403)
            self._sessions.pop(session_id, None)
        response = redirect('/', code=303)
        response.delete_cookie(self._session_cookie, secure=True, httponly=True, samesite='Lax')
        return response

    def _exchange(
        self, code: str, response_issuer: str | None, pending: PendingSignIn
    ) -> SignedInSession:
        """
        Redeem the code and verify the provider's signed identity claims.

        :param code Single-use authorisation code.
        :param response_issuer Issuer included in the callback when the provider sends it.
        :param pending Browser-bound attempt containing the verifier and nonce.

        :return Verified server-side browser session.

        :raise ValueError If the response cannot establish a valid identity.
        """
        metadata = pending.metadata
        issuer = metadata['issuer']
        if response_issuer is not None and response_issuer != issuer:
            raise ValueError('The callback issuer does not match the provider.')
        with self._oauth_client() as client:
            tokens = client.fetch_token(
                metadata['token_endpoint'], code=code, code_verifier=pending.verifier,
                timeout=10, verify=self._verify, allow_redirects=False,
            )
        if not all(
            isinstance(tokens.get(key), str) and tokens[key] for key in ('id_token', 'access_token')
        ):
            raise ValueError('The provider did not return both tokens.')
        supported_algorithms = metadata.get('id_token_signing_alg_values_supported', ['RS256'])
        algorithms = [
            algorithm
            for algorithm in ('RS256', 'RS384', 'RS512', 'PS256', 'PS384', 'PS512', 'ES256', 'ES384', 'ES512')
            if algorithm in supported_algorithms
        ]
        if not algorithms:
            raise ValueError('The provider does not advertise a supported signing algorithm.')
        key_set = KeySet.import_key_set(self._read_provider_json(metadata['jwks_uri']))
        decoded = jwt.decode(tokens['id_token'], key_set, algorithms=algorithms)
        claims = CodeIDToken(
            decoded.claims, decoded.header,
            {'iss': {'values': [issuer]}, 'aud': {'values': [self._configuration.oidc_client_id]}},
            {
                'client_id': self._configuration.oidc_client_id,
                'nonce': pending.nonce,
                'access_token': tokens['access_token'],
            },
        )
        claims.validate(leeway=30)
        subject = claims['sub']
        expires_at = min(float(claims['exp']), time() + self._session_lifetime)
        access_expiry = tokens.get('expires_at')
        if self._configuration.apigee_base_url is not None and isinstance(access_expiry, (int, float)):
            expires_at = min(expires_at, access_expiry)
        if not isinstance(subject, str) or not subject or expires_at <= time():
            raise ValueError('The identity is missing or expired.')
        label = self._display_email(claims)
        if label is None:
            label = self._fetch_userinfo_email(
                metadata.get('userinfo_endpoint'), subject, tokens['access_token']
            )
        if label is None:
            name = claims.get('name') or claims.get('preferred_username')
            label = name if isinstance(name, str) and name.strip() else None
        return SignedInSession(
            label=label, logout_token=token_urlsafe(32), tokens=dict(tokens), deadline=expires_at,
        )

    def _fetch_userinfo_email(
        self, endpoint: str | None, subject: str, access_token: str
    ) -> str | None:
        """
        Read the email from UserInfo for the same account as the verified ID token.

        :param endpoint Optional UserInfo URL from the provider discovery document.
        :param subject Subject verified in the ID token.
        :param access_token Access token issued during the same sign-in.

        :return Email for display when available.
        """
        if not endpoint:
            return None
        try:
            self._validate_provider_url(endpoint)
            profile = self._read_provider_json(
                endpoint, headers={'Authorization': f'Bearer {access_token}'},
            )
        except (requests.RequestException, ValueError, TypeError) as error:
            current_app.logger.warning('Single Sign-On UserInfo failed (%s).', type(error).__name__)
            return None
        if profile.get('sub') != subject:
            current_app.logger.warning('Single Sign-On UserInfo subject did not match the ID token.')
            return None
        return self._display_email(profile)

    @staticmethod
    def _display_email(claims: dict) -> str | None:
        """
        Select an account email for display, allowing a missing verification flag.

        :param claims Claims from the verified ID token or matching UserInfo response.

        :return Account email address, if supplied and eligible for display.
        """
        email = claims.get('email')
        if claims.get('email_verified', True) is True and isinstance(email, str) and email.strip():
            return email.strip()
        return None

    def _oauth_client(self) -> OAuth2Session:
        """
        Build the provider client using the registered code flow settings.

        :return Short-lived client used for one authorisation operation.
        """
        return OAuth2Session(
            self._configuration.oidc_client_id,
            self._configuration.oidc_client_secret.get_secret_value(),
            token_endpoint_auth_method='client_secret_post', scope='openid email',
            code_challenge_method='S256', redirect_uri=self._configuration.oidc_redirect_uri,
        )

    def _metadata(self) -> dict:
        """
        Discover the provider endpoints and require HTTPS for each.

        :return Discovery document from the configured provider.

        :raise ValueError If a required endpoint URL is unsafe.
        """
        metadata = self._read_provider_json(str(self._configuration.oidc_discovery_url))
        for key in ('issuer', 'authorization_endpoint', 'token_endpoint', 'jwks_uri'):
            self._validate_provider_url(metadata[key])
        return metadata

    @staticmethod
    def _validate_provider_url(value: str) -> None:
        """
        Require a provider endpoint suitable for HTTPS requests.

        :param value Endpoint from the configured discovery document.

        :raise ValueError If the URL is invalid or includes credentials or a fragment.
        """
        url = AnyHttpUrl(value)
        if (
            url.scheme != 'https'
            or url.username is not None
            or url.password is not None
            or url.fragment is not None
        ):
            raise ValueError('Invalid provider endpoint.')

    def _read_provider_json(self, url: str, *, headers: dict[str, str] | None = None) -> dict:
        """
        Read a provider JSON document with certificate validation.

        :param url Trusted HTTPS URL for the provider document.
        :param headers Optional headers for an authenticated provider request.

        :return Parsed JSON object.

        :raise ValueError If the provider does not return a JSON object.
        """
        with requests.get(
            url, headers=headers, timeout=10, verify=self._verify, allow_redirects=False,
        ) as response:
            response.raise_for_status()
            if response.status_code != 200:
                raise ValueError('Unexpected provider response.')
            document = response.json()
        if not isinstance(document, dict):
            raise ValueError('Expected a provider JSON object.')
        return document

    @staticmethod
    def _failure(status: int = 400, *, clear_pending: bool = False) -> Response:
        """
        Show a retry link without exposing provider errors or response details.

        :param status HTTP status returned to the browser.
        :param clear_pending Whether this request consumed the sign-in attempt.

        :return Generic sign-in error page.
        """
        response = Response(
            '<!doctype html><title>MOSAIC Single Sign-On</title>'
            '<p>Single Sign-On could not be completed.</p>'
            '<a href="/">Return to MOSAIC and try again</a>',
            status=status, mimetype='text/html',
        )
        if clear_pending:
            response.delete_cookie(
                OidcSignIn._pending_cookie, secure=True, httponly=True, samesite='Lax'
            )
        return response

    @staticmethod
    def _set_cookie(response: Response, name: str, value: str, max_age: int) -> None:
        """
        Add a host-only HTTPS cookie containing an opaque handle.

        :param response Response carrying the cookie.
        :param name Cookie name.
        :param value Random server-side record identifier.
        :param max_age Cookie lifetime in seconds.
        """
        response.set_cookie(name, value, max_age=max_age, secure=True, httponly=True, samesite='Lax')
