import base64
import json
import unittest
from hashlib import sha256
from time import time
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests
from joserfc import jwt
from joserfc.jwk import RSAKey

from mosaic_gui.gui_application import GuiApplication
from mosaic_gui.gui_configuration import GuiConfiguration


class TestOidcSignIn(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        """
        Generate test-only signing keys and synthetic provider settings.
        """
        cls.key = RSAKey.generate_key(2048, parameters={'kid': 'test-key'})
        cls.other_key = RSAKey.generate_key(2048, parameters={'kid': 'test-key'})
        cls.origin = 'https://localhost:8050'
        cls.issuer = 'https://identity.example.com'
        cls.discovery = f'{cls.issuer}/.well-known/openid-configuration'

    def setUp(self) -> None:
        """
        Run the GUI against synthetic HTTPS responses with no live credentials.
        """
        self.application = GuiApplication.create_application(GuiConfiguration(
            auth_mode='oidc', oidc_discovery_url=self.discovery,
            oidc_client_id='test-client', oidc_client_secret='test-client-secret',
            oidc_redirect_uri=f'{self.origin}/auth/callback',
        ))
        self.browser = self.application.server.test_client()
        self.claims = {}
        self.userinfo = None
        self.userinfo_status = 200
        self.userinfo_requests = 0
        self.signing_key = self.key
        self.exchanges = []
        outbound = patch.object(requests.Session, 'send', side_effect=self._send)
        outbound.start()
        self.addCleanup(outbound.stop)

    def _send(self, prepared: requests.PreparedRequest, **options) -> requests.Response:
        """
        Return discovery, signing keys or a signed code-flow response.

        :param prepared Prepared outbound request made by the GUI.
        :param options HTTP client send options.

        :return Synthetic identity provider response.
        """
        self.assertTrue(options['verify'])
        status_code = 200
        if prepared.url == self.discovery:
            data = {
                'issuer': self.issuer,
                'authorization_endpoint': f'{self.issuer}/authorize',
                'token_endpoint': f'{self.issuer}/token',
                'jwks_uri': f'{self.issuer}/keys',
                'id_token_signing_alg_values_supported': ['RS256'],
            }
            if self.userinfo is not None:
                data['userinfo_endpoint'] = f'{self.issuer}/userinfo'
        elif prepared.url == f'{self.issuer}/keys':
            data = {'keys': [self.key.as_dict(private=False)]}
        elif prepared.url == f'{self.issuer}/userinfo':
            self.assertEqual(prepared.headers['Authorization'], 'Bearer test-access-token')
            self.userinfo_requests += 1
            data = self.userinfo
            status_code = self.userinfo_status
        else:
            self.assertEqual(prepared.url, f'{self.issuer}/token')
            self.assertEqual(prepared.method, 'POST')
            self.assertNotIn('Authorization', prepared.headers)
            self.exchanges.append(parse_qs(prepared.body))
            data = {
                'token_type': 'Bearer',
                'access_token': 'test-access-token',
                'refresh_token': 'test-refresh-token',
                'id_token': jwt.encode(
                    {'alg': 'RS256', 'kid': 'test-key'}, self.claims, self.signing_key,
                ),
            }
        response = requests.Response()
        response.status_code = status_code
        response.url = prepared.url
        response._content = json.dumps(data).encode()
        response._content_consumed = True
        return response

    def _begin(self) -> dict:
        """
        Start sign-in and prepare the matching synthetic identity claims.

        :return Parameters sent in the provider redirect.
        """
        reply = self.browser.get('/auth/login', base_url=self.origin)
        self.assertEqual(reply.status_code, 302)
        self.assertIn('Secure; HttpOnly; Path=/; SameSite=Lax', reply.headers['Set-Cookie'])
        redirect = urlsplit(reply.location)
        self.assertEqual(f'{redirect.scheme}://{redirect.netloc}{redirect.path}', f'{self.issuer}/authorize')
        query = parse_qs(redirect.query)
        self.claims = {
            'iss': self.issuer,
            'aud': 'test-client',
            'sub': 'test-user',
            'name': 'Test User',
            'iat': int(time()),
            'exp': int(time()) + 600,
            'nonce': query['nonce'][0],
        }
        return query

    def _finish(self, state: str):
        """
        Send the provider callback through the browser.

        :param state Value returned by the identity provider.

        :return GUI callback response.
        """
        return self.browser.get(
            '/auth/callback', base_url=self.origin,
            query_string={'state': state, 'code': 'test-code', 'iss': self.issuer},
        )

    def test_code_exchange_session_and_local_sign_out(self) -> None:
        """
        Verify the real client exchange and the browser-visible session lifecycle.
        """
        def read_layout():
            """
            Read the current signed-in or signed-out Dash layout.

            :return Browser-visible component data.
            """
            return self.browser.get('/_dash-layout', base_url=self.origin).get_json()

        self.assertIn('Sign in with Single Sign-On', str(read_layout()))
        query = self._begin()
        self.assertEqual(query['scope'], ['openid email'])
        self.assertEqual(query['code_challenge_method'], ['S256'])
        self.assertEqual(query['redirect_uri'], [f'{self.origin}/auth/callback'])
        result = self._finish(query['state'][0])
        self.assertEqual(result.status_code, 303)
        self.assertEqual(result.location, '/')
        self.assertIn('Secure; HttpOnly; Path=/; SameSite=Lax', result.headers.getlist('Set-Cookie')[-1])
        form = self.exchanges[0]
        self.assertEqual(form['grant_type'], ['authorization_code'])
        self.assertEqual(form['client_secret'], ['test-client-secret'])
        challenge = base64.urlsafe_b64encode(sha256(form['code_verifier'][0].encode()).digest())
        self.assertEqual(query['code_challenge'], [challenge.rstrip(b'=').decode()])
        layout = read_layout()
        self.assertIn('Test User', str(layout))
        self.assertNotIn('test-access-token', str(layout))
        self.assertNotIn('test-refresh-token', str(layout))
        self.assertNotIn('test-client-secret', str(layout))
        self.assertEqual(self._finish(query['state'][0]).status_code, 400)
        self.assertEqual(self.browser.post('/auth/logout', base_url=self.origin).status_code, 403)
        card = layout['props']['children'][1]['props']['children']['props']['children'][1]
        controls = card['props']['children']['props']['children']
        logout_form = next(control for control in controls if control['type'] == 'Form')
        logout_token = logout_form['props']['children'][0]['props']['value']
        session_cookie = self.browser.get_cookie('__Host-mosaic-oidc-session', domain='localhost')
        result = self.browser.post(
            '/auth/logout', base_url=self.origin, data={'logout_token': logout_token},
        )
        self.assertEqual(result.status_code, 303)
        self.browser.set_cookie(session_cookie.key, session_cookie.value, domain='localhost')
        self.assertIn('Sign in with Single Sign-On', str(read_layout()))

    def test_verified_id_token_email_takes_precedence_over_userinfo(self) -> None:
        """
        Display the verified ID token email without an extra provider request.
        """
        self.userinfo = {'sub': 'test-user'}
        query = self._begin()
        self.claims.update(email='signed-in@example.com', email_verified=True)
        self.assertEqual(self._finish(query['state'][0]).status_code, 303)
        layout = self.browser.get('/_dash-layout', base_url=self.origin).get_data(as_text=True)
        self.assertIn('signed-in@example.com', layout)
        self.assertEqual(self.userinfo_requests, 0)

    def test_userinfo_email_requires_matching_subject_and_accepts_missing_verification(self) -> None:
        """
        Display an eligible UserInfo email or retain a label-free sign-in.
        """
        email = 'profile@example.com'
        for subject, verified, status, visible in (
            ('test-user', True, 200, True),
            ('test-user', None, 200, True),
            ('other-user', True, 200, False),
            ('test-user', False, 200, False),
            ('test-user', True, 503, False),
        ):
            with self.subTest(subject=subject, verified=verified, status=status):
                self.userinfo = {'sub': subject, 'email': email}
                if verified is not None:
                    self.userinfo['email_verified'] = verified
                self.userinfo_status = status
                query = self._begin()
                del self.claims['name']
                self.assertEqual(self._finish(query['state'][0]).status_code, 303)
                layout = self.browser.get('/_dash-layout', base_url=self.origin).get_data(as_text=True)
                self.assertIn('Signed in', layout)
                self.assertNotIn('test-user', layout)
                self.assertNotIn('other-user', layout)
                self.assertEqual(email in layout, visible)
        self.assertEqual(self.userinfo_requests, 5)

    def test_state_is_bound_to_the_browser_and_checked_before_exchange(self) -> None:
        """
        Reject a wrong state or a callback from a browser without the attempt cookie.
        """
        query = self._begin()
        other_browser = self.application.server.test_client()
        response = other_browser.get(
            '/auth/callback', base_url=self.origin,
            query_string={'state': query['state'][0], 'code': 'test-code'},
        )
        self.assertEqual(response.status_code, 400)
        invalid_state = self._finish('wrong-state')
        self.assertEqual(invalid_state.status_code, 400)
        self.assertIn('Single Sign-On could not be completed.', invalid_state.get_data(as_text=True))
        self.assertEqual(self.exchanges, [])

    def test_invalid_identity_tokens_fail_closed(self) -> None:
        """
        Reject mismatched claims and signatures before creating a browser session.
        """
        for claim, value in (
            ('aud', 'different-client'), ('iss', 'https://other.example.com'),
            ('nonce', 'different-nonce'), ('exp', 1), ('signature', None),
        ):
            with self.subTest(claim=claim):
                query = self._begin()
                if claim == 'signature':
                    self.signing_key = self.other_key
                else:
                    self.claims[claim] = value
                self.assertEqual(self._finish(query['state'][0]).status_code, 400)
                self.assertIsNone(
                    self.browser.get_cookie('__Host-mosaic-oidc-session', domain='localhost')
                )
