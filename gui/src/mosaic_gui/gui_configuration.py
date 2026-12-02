import os
import ssl
from pathlib import Path
from sys import platform
from typing import Literal, Self

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, SecretStr, model_validator


class GuiConfiguration(BaseModel):
    model_config = ConfigDict(
        extra='forbid', frozen=True, validate_default=True, hide_input_in_errors=True
    )

    auth_mode: Literal['pilot', 'oidc'] = Field(
        default_factory=lambda: os.getenv('MOSAIC_GUI_AUTH_MODE', 'pilot'),
    )
    oidc_discovery_url: AnyHttpUrl | None = Field(
        default_factory=lambda: os.getenv('MOSAIC_GUI_OIDC_DISCOVERY_URL') or None,
    )
    oidc_client_id: str | None = Field(
        default_factory=lambda: os.getenv('MOSAIC_GUI_OIDC_CLIENT_ID') or None,
    )
    oidc_client_secret: SecretStr | None = Field(
        default_factory=lambda: os.getenv('MOSAIC_GUI_OIDC_CLIENT_SECRET') or None,
    )
    oidc_redirect_uri: str | None = Field(
        default_factory=lambda: os.getenv('MOSAIC_GUI_OIDC_REDIRECT_URI') or None,
    )
    apigee_base_url: AnyHttpUrl | None = Field(
        default_factory=lambda: os.getenv('MOSAIC_GUI_APIGEE_BASE_URL') or None,
        description='HTTPS Agent proxy base URL, including its configured base path.',
    )

    backend_url: str = Field(
        default_factory=lambda: os.getenv(
            'MOSAIC_GUI_BACKEND_URL', 'http://127.0.0.1:8000'
        ),
        description='Public backend origin; browser calls go there directly.',
    )
    host: str = Field(
        default_factory=lambda: os.getenv('MOSAIC_GUI_HOST', '127.0.0.1'),
        min_length=1,
        description='GUI listener address, independent of the backend.',
    )
    port: int = Field(
        default_factory=lambda: os.getenv('MOSAIC_GUI_PORT', '8050'),
        gt=0,
        le=65535,
        description='Standalone GUI listener port.',
    )
    scheme: Literal['http', 'https'] = Field(
        default_factory=lambda: os.getenv('MOSAIC_GUI_SCHEME', 'http'),
        description='Explicit listener protocol; never inferred from certificate files.',
    )
    tls_cert_file: Path | None = Field(
        default_factory=lambda: os.getenv('MOSAIC_GUI_TLS_CERT_FILE') or None,
        description='External PEM certificate chain for the HTTPS listener.',
    )
    tls_key_file: Path | None = Field(
        default_factory=lambda: os.getenv('MOSAIC_GUI_TLS_KEY_FILE') or None,
        description='External PEM private key matching the HTTPS certificate.',
    )
    organisation_logo_path: Path | None = Field(
        default_factory=lambda: os.getenv('MOSAIC_GUI_ORGANISATION_LOGO_PATH') or None,
        description='Optional private PNG outside packaged public assets.',
    )
    organisation_logo_width: int = Field(
        default_factory=lambda: os.getenv('MOSAIC_GUI_ORGANISATION_LOGO_WIDTH', '88'),
        ge=24,
        le=320,
        description='Maximum organisation PNG width in CSS pixels.',
    )
    organisation_logo_height: int = Field(
        default_factory=lambda: os.getenv('MOSAIC_GUI_ORGANISATION_LOGO_HEIGHT', '40'),
        ge=16,
        le=120,
        description='Maximum organisation PNG height; preserve aspect ratio.',
    )

    @model_validator(mode='after')
    def validate_configuration(self) -> Self:
        """
        Validate the API origin, listener TLS material and optional PNG.

        :return: Validated standalone GUI configuration.

        :raises ValueError: If the origin, TLS configuration or PNG is invalid.
        :raises OSError: If a configured file cannot be read.
        """
        if self.auth_mode == 'oidc':
            if not all((
                self.oidc_discovery_url,
                self.oidc_client_id,
                self.oidc_client_secret,
                self.oidc_redirect_uri,
            )):
                raise ValueError(
                    'OIDC requires a discovery URL, client ID, client secret and redirect URI.'
                )
            redirect_url = AnyHttpUrl(self.oidc_redirect_uri)
            for oidc_url in (self.oidc_discovery_url, redirect_url):
                if (
                    oidc_url.scheme != 'https'
                    or oidc_url.username is not None
                    or oidc_url.password is not None
                    or oidc_url.query is not None
                    or oidc_url.fragment is not None
                ):
                    raise ValueError(
                        'OIDC URLs require HTTPS and cannot include credentials, queries or fragments.'
                    )
            if redirect_url.path != '/auth/callback':
                raise ValueError('The OIDC redirect URI must end in /auth/callback.')
        if self.apigee_base_url is not None:
            url = self.apigee_base_url
            if (
                self.auth_mode != 'oidc' or url.scheme != 'https'
                or url.username is not None or url.password is not None
                or url.query is not None or url.fragment is not None
            ):
                raise ValueError('The Apigee base URL requires OIDC and HTTPS without credentials, queries or fragments.')
        if self.scheme == 'http':
            if self.tls_cert_file is not None or self.tls_key_file is not None:
                raise ValueError('TLS files require MOSAIC_GUI_SCHEME=https.')
        else:
            if platform == 'win32':
                raise ValueError('The Windows GUI listener supports HTTP only. Use MOSAIC_GUI_SCHEME=http or terminate TLS upstream.')
            if self.tls_cert_file is None or self.tls_key_file is None:
                raise ValueError('HTTPS requires both a certificate and private key.')
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            try:
                context.load_cert_chain(
                    str(self.tls_cert_file), str(self.tls_key_file), password=''
                )
            except (OSError, ValueError) as error:
                raise ValueError(
                    'Unable to load the GUI TLS certificate and private key; '
                    'check their format, readability and matching key. '
                    'The key must be unencrypted.'
                ) from error
        url = AnyHttpUrl(self.backend_url)
        if (
            url.username is not None
            or url.password is not None
            or url.query is not None
            or url.fragment is not None
            or url.path not in (None, '/')
        ):
            raise ValueError(
                'The GUI backend URL must be an origin without credentials.'
            )
        if str(url).removesuffix('/') != self.backend_url:
            raise ValueError(
                'The GUI backend URL must be canonical without a trailing slash.'
            )
        if url.scheme == 'http' and url.host not in {'localhost', '127.0.0.1', '[::1]'}:
            raise ValueError('HTTP is permitted only for a local loopback backend.')
        if self.organisation_logo_path is not None:
            with self.organisation_logo_path.open('rb') as logo:
                if logo.read(8) != b'\x89PNG\r\n\x1a\n':
                    raise ValueError('The organisation logo must be a PNG file.')
        return self
