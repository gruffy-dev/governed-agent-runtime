import base64
import json
import unittest
from hashlib import sha256
from time import time
from unittest.mock import Mock, patch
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
        self.configuration = GuiConfiguration(
            auth_mode='oidc', oidc_discovery_url=self.discovery,
            oidc_client_id='test-client', oidc_client_secret='test-client-secret',
            oidc_redirect_uri=f'{self.origin}/auth/callback',
        )
        self.application = GuiApplication.create_application(self.configuration)
        self.browser = self.application.server.test_client()
        self.claims = {}
        self.userinfo = None
        self.userinfo_status = 200
        self.userinfo_requests = 0
        self.signing_key = self.key
        self.exchanges = []
        self.gateway_requests = []
        self.gateway_response = None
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
        if prepared.url.startswith('https://gateway.example.com/'):
            self.gateway_requests.append((prepared, options))
            return self.gateway_response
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

    def _enable_gateway(self) -> None:
        """
        Enable the Agent proxy with a synthetic gateway base path.
        """
        configuration = GuiConfiguration(
            auth_mode='oidc', oidc_discovery_url=self.discovery,
            oidc_client_id=self.configuration.oidc_client_id,
            oidc_client_secret=self.configuration.oidc_client_secret,
            oidc_redirect_uri=self.configuration.oidc_redirect_uri,
            apigee_base_url='https://gateway.example.com/mosaic',
        )
        self.application = GuiApplication.create_application(configuration)
        self.browser = self.application.server.test_client()

    def _gateway_json(self, status_code: int, data: dict) -> requests.Response:
        """
        Build an upstream JSON response for the simulated gateway.

        :param status_code HTTP status returned by the gateway.
        :param data JSON payload returned by the gateway.

        :return Mockable Requests response.
        """
        response = requests.Response()
        response.status_code = status_code
        response.headers['Content-Type'] = 'application/json'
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

    def test_gateway_forwards_session_tokens_and_only_workspace_operations(self) -> None:
        """
        Require a local session, same-origin writes and an allowed method and route.
        """
        self._enable_gateway()
        workspace = '/api/v1/workspace'
        self.assertEqual(self.browser.get(workspace, base_url=self.origin).status_code, 401)
        self.assertEqual(self.gateway_requests, [])
        query = self._begin()
        self.assertEqual(self._finish(query['state'][0]).status_code, 303)
        layout_reply = self.browser.get('/_dash-layout', base_url=self.origin)
        layout = layout_reply.get_json()
        self.assertEqual(layout['props']['data-backend-url'], '')
        self.assertIn('Test User', str(layout))
        self.assertNotIn('gateway.example.com', str(layout))
        self.assertNotIn('test-access-token', str(layout))
        self.assertNotIn('gateway.example.com', layout_reply.headers['Content-Security-Policy'])
        self.assertEqual(self.browser.get('/api/v1/admin/users', base_url=self.origin).status_code, 404)
        for origin in (None, 'https://other.example.com'):
            headers = {'Origin': origin} if origin else {}
            denied = self.browser.post(
                '/api/v1/conversations', base_url=self.origin, headers=headers, json={},
            )
            self.assertEqual(denied.status_code, 403)
        self.assertEqual(self.gateway_requests, [])

        self.gateway_response = self._gateway_json(202, {'status': 'queued'})
        self.gateway_response.headers.update({
            'X-Correlation-ID': '12345678-1234-1234-1234-123456789abc',
            'Set-Cookie': 'synthetic-upstream-cookie=invalid',
        })
        conversation_id = '12345678-1234-1234-1234-123456789abc'
        reply = self.browser.post(
            f'/api/v1/conversations/{conversation_id}/jobs', base_url=self.origin,
            headers={
                'Origin': self.origin, 'Authorization': 'Bearer browser-supplied',
                'X-User-Token': 'browser-supplied', 'Idempotency-Key': conversation_id,
            },
            json={'text': 'Hello'},
        )
        self.assertEqual(reply.status_code, 202)
        self.assertEqual(reply.get_json(), {'status': 'queued'})
        self.assertEqual(reply.headers['X-Correlation-ID'], conversation_id)
        self.assertNotIn('Set-Cookie', reply.headers)
        outbound, options = self.gateway_requests[-1]
        self.assertEqual(
            outbound.url, f'https://gateway.example.com/mosaic/api/v1/conversations/{conversation_id}/jobs',
        )
        self.assertEqual(outbound.headers['Authorization'], 'Bearer test-access-token')
        self.assertEqual(
            jwt.decode(outbound.headers['X-User-Token'], self.key).claims['sub'], 'test-user',
        )
        self.assertNotIn('Cookie', outbound.headers)
        self.assertNotIn('Origin', outbound.headers)
        self.assertEqual(outbound.headers['Idempotency-Key'], conversation_id)
        self.assertEqual(json.loads(outbound.body), {'text': 'Hello'})
        self.assertFalse(options['allow_redirects'])

        self.gateway_response = self._gateway_json(401, {'detail': 'private test diagnostic'})
        refused = self.browser.get(workspace, base_url=self.origin)
        self.assertEqual(refused.status_code, 401)
        self.assertEqual(refused.get_json(), {'error_code': 'gateway_access_rejected'})

    def test_gateway_stream_reads_incrementally_and_closes_on_disconnect(self) -> None:
        """
        Relay available bytes and release the upstream response when the browser detaches.
        """
        self._enable_gateway()
        query = self._begin()
        self.assertEqual(self._finish(query['state'][0]).status_code, 303)
        response = requests.Response()
        response.status_code = 200
        response.headers['Content-Type'] = 'text/event-stream'
        response.raw = Mock()
        response.raw.read1.side_effect = [b'id: 4\ndata: {}\n\n', b'id: 5\ndata: {}\n\n', b'']
        self.gateway_response = response
        job_id = '12345678-1234-1234-1234-123456789abc'
        browser_stream = self.browser.get(
            f'/api/v1/conversations/jobs/{job_id}/events?after=3',
            base_url=self.origin, buffered=False,
        )
        self.addCleanup(browser_stream.close)
        self.assertEqual(browser_stream.status_code, 200)
        self.assertEqual(browser_stream.headers['X-Accel-Buffering'], 'no')
        self.assertEqual(next(iter(browser_stream.response)), b'id: 4\ndata: {}\n\n')
        response.raw.read1.assert_called_once()
        outbound, options = self.gateway_requests[-1]
        self.assertEqual(
            outbound.url, f'https://gateway.example.com/mosaic/api/v1/conversations/jobs/{job_id}/events?after=3',
        )
        self.assertTrue(options['stream'])
        browser_stream.close()
        response.raw.close.assert_called()
