from collections.abc import Iterator
from json import loads
from re import compile

import requests
from authlib.integrations.requests_client import OAuth2Auth
from flask import Flask, Response, current_app, jsonify, request
from pydantic import AnyHttpUrl
from urllib3.exceptions import HTTPError

from .gui_configuration import GuiConfiguration
from .oidc_sign_in import OidcSignIn


class ApigeeProxy:
    _uuid = r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}'
    _operations = {
        'GET': compile(
            rf'(?:workspace|catalogue|skills/catalogue|conversations(?:/{_uuid}|/jobs/{_uuid}(?:/events)?)?)'
        ),
        'POST': compile(rf'(?:workspace/skills|conversations(?:/{_uuid}/jobs|/jobs/{_uuid}/stop)?)'),
    }
    _correlation_id = compile(_uuid)
    _error_code = compile(r'[a-z][a-z0-9_]{0,63}')
    _maximum_body_bytes = 256 * 1024
    _maximum_response_bytes = 8 * 1024 * 1024
    _maximum_query_bytes = 8192

    def __init__(self, configuration: GuiConfiguration, sign_in: OidcSignIn, ca_bundle: str | None) -> None:
        """
        Bind the browser API to the configured Apigee Agent proxy.

        :param configuration Frontend settings with the gateway and callback URLs.
        :param sign_in Dash's server-side session service.
        :param ca_bundle Optional CA bundle used for gateway TLS verification.
        """
        self._base_url = str(configuration.apigee_base_url).rstrip('/')
        callback = AnyHttpUrl(configuration.oidc_redirect_uri)
        self._browser_origin = str(callback).removesuffix('/auth/callback')
        self._sign_in = sign_in
        self._verify = ca_bundle or True

    def register(self, server: Flask) -> None:
        """
        Register the same-origin frontend API.

        :param server Flask application serving Dash.
        """
        server.add_url_rule(
            '/api/v1/<path:resource>', view_func=self.forward,
            methods=['GET', 'POST'], provide_automatic_options=False,
        )

    def forward(self, resource: str) -> Response:
        """
        Forward an allowed request using the current Dash session's token pair.

        :param resource Path below the public API prefix.

        :return Public JSON response or an incremental event stream.
        """
        method = request.method
        pattern = self._operations.get(method)
        if pattern is None or not pattern.fullmatch(resource):
            return self._failure(404, 'route_unavailable')
        if method == 'POST' and request.headers.get('Origin') != self._browser_origin:
            return self._failure(403, 'origin_not_allowed')
        session = self._sign_in.current_session()
        if session is None:
            return self._failure(401, 'sign_in_required')

        if len(request.query_string) > self._maximum_query_bytes:
            return self._failure(414, 'request_too_large')
        try:
            query = request.query_string.decode('ascii')
        except UnicodeDecodeError:
            return self._failure(400, 'invalid_request')
        target = f'{self._base_url}/api/v1/{resource}'
        if query:
            target += '?' + query

        streaming = resource.endswith('/events')
        headers = {
            'X-User-Token': session.tokens['id_token'],
            'Accept': 'text/event-stream' if streaming else 'application/json',
            'Accept-Encoding': 'identity',
        }
        if method == 'POST':
            request.max_content_length = self._maximum_body_bytes
            if request.content_length is not None and request.content_length > self._maximum_body_bytes:
                return self._failure(413, 'request_too_large')
            body = request.get_data(cache=False)
            if body:
                if request.mimetype != 'application/json':
                    return self._failure(415, 'invalid_request')
                headers['Content-Type'] = 'application/json'
            submission_key = request.headers.get('Idempotency-Key')
            if submission_key:
                headers['Idempotency-Key'] = submission_key
        else:
            body = None

        try:
            upstream = requests.request(
                method, target, headers=headers, data=body,
                auth=OAuth2Auth({'access_token': session.tokens['access_token']}),
                stream=True, allow_redirects=False, verify=self._verify,
                timeout=(5, 60 if streaming else 12),
            )
        except requests.RequestException as error:
            current_app.logger.warning('MOSAIC API connection failed (%s).', type(error).__name__)
            return self._failure(502, 'gateway_unavailable')

        correlation = upstream.headers.get('X-Correlation-ID', '')
        response_headers = (
            {'X-Correlation-ID': correlation} if self._correlation_id.fullmatch(correlation) else {}
        )
        media_type = upstream.headers.get('Content-Type', '').split(';', 1)[0].strip().lower()
        if upstream.ok and streaming and media_type == 'text/event-stream':
            response = Response(self._stream(upstream), mimetype='text/event-stream', headers=response_headers)
            response.headers['X-Accel-Buffering'] = 'no'
            response.call_on_close(upstream.close)
            return response

        with upstream:
            status = upstream.status_code
            if status == 204 and not streaming:
                return Response(status=204, headers=response_headers)
            if status in (401, 403):
                return self._failure(status, 'gateway_access_rejected', response_headers)
            if not (200 <= status < 300 or 400 <= status < 500):
                return self._failure(502, 'gateway_unavailable', response_headers)
            if media_type != 'application/json' or (streaming and status < 400):
                return self._failure(status if status >= 400 else 502, 'invalid_response', response_headers)
            try:
                content = bytearray()
                for chunk in upstream.iter_content(chunk_size=64 * 1024):
                    content.extend(chunk)
                    if len(content) > self._maximum_response_bytes:
                        return self._failure(502, 'response_too_large', response_headers)
                if status >= 400:
                    payload = loads(content)
                    code = payload.get('error_code') if isinstance(payload, dict) else None
                    safe_code = code if isinstance(code, str) and self._error_code.fullmatch(code) else 'request_failed'
                    return self._failure(status, safe_code, response_headers)
            except (requests.RequestException, ValueError):
                return self._failure(502, 'invalid_response', response_headers)
            return Response(bytes(content), status=status, mimetype='application/json', headers=response_headers)

    @staticmethod
    def _stream(upstream: requests.Response) -> Iterator[bytes]:
        """
        Relay available bytes without waiting for a complete event or response.

        :param upstream Open gateway event response.

        :return Stream of response bytes.
        """
        try:
            while chunk := upstream.raw.read1(16 * 1024, decode_content=True):
                yield chunk
        except HTTPError:
            return
        finally:
            upstream.close()

    @staticmethod
    def _failure(status: int, code: str, headers: dict[str, str] | None = None) -> Response:
        """
        Return safe error details with an optional correlation reference.

        :param status HTTP status for the browser.
        :param code Public error code.
        :param headers Filtered upstream response headers.

        :return Public JSON error response.
        """
        response = jsonify(error_code=code)
        response.status_code = status
        if headers:
            response.headers.update(headers)
        return response
