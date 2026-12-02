from os import getenv
from pathlib import Path
from sys import platform

from dash import Dash, html
from flask import Response, has_request_context, send_file

from .apigee_proxy import ApigeeProxy
from .catalogue_view import register_catalogue
from .chat_composer import register_chat_composer
from .conversation_sidebar import (
    register_conversation_sidebar,
    register_sidebar_visibility,
)
from .gui_configuration import GuiConfiguration
from .gui_layout import GuiLayout
from .oidc_sign_in import OidcSignIn
from .skill_editor import register_skill_editor
from .skill_views import register_skill_callbacks
from .transcript_renderer import TranscriptRenderer


class GuiApplication:
    @staticmethod
    def create_application(configuration: GuiConfiguration | None = None) -> Dash:
        """
        Create a standalone Dash app with local presentation callbacks and browser API access.

        :param configuration: Optional operator-owned GUI configuration.

        :return: Dash application serving the GUI.
        """
        configuration = configuration or GuiConfiguration()
        application = Dash(
            __name__,
            assets_folder=str(Path(__file__).parent / 'assets'),
            title='MOSAIC | Agent workspace',
            update_title=None,
        )
        layout = GuiLayout(configuration)
        if configuration.auth_mode == 'pilot' or configuration.apigee_base_url is not None:
            register_catalogue(application)
            register_skill_callbacks(application)
            register_skill_editor(application)
            register_conversation_sidebar(application)
            register_sidebar_visibility(application)
            register_chat_composer(application)
            TranscriptRenderer.register(application)
        if configuration.auth_mode == 'oidc':
            ca_bundle = getenv('SSL_CERT_FILE')
            sign_in = OidcSignIn(configuration, ca_bundle)
            sign_in.register(application.server)
            if configuration.apigee_base_url is not None:
                ApigeeProxy(configuration, sign_in, ca_bundle).register(application.server)

            def corporate_layout() -> html.Div:
                """
                Render the Single Sign-On screen for the requesting browser.

                :return Sign-in screen or confirmation for a verified Dash session.
                """
                session = sign_in.current_session() if has_request_context() else None
                label = session.label if session else None
                logout_token = session.logout_token if session else None
                if configuration.apigee_base_url is not None:
                    return layout.create_layout(label, logout_token)
                return layout.create_corporate_layout(label, logout_token)

            application.layout = corporate_layout
        else:
            application.layout = layout.create_layout()
        application.index_string = """<!DOCTYPE html>
<html><head>{%metas%}<title>{%title%}</title>
<link rel="icon" type="image/svg+xml" href="/assets/tangram.svg">{%css%}</head>
<body>{%app_entry%}<footer>{%config%}{%scripts%}{%renderer%}</footer></body></html>"""

        @application.server.after_request
        def protect_response(response: Response) -> Response:
            """
            Prevent caching user pages, framing, and third-party model-content loads.

            :param response: GUI HTTP response receiving security headers.

            :return: Response with a constrained browser resource policy.
            """
            response.headers['Cache-Control'] = 'no-store'
            response.headers['X-Content-Type-Options'] = 'nosniff'
            response.headers['Referrer-Policy'] = 'no-referrer'
            connect_sources = "'self'"
            form_sources = "'self'"
            if configuration.auth_mode == 'pilot':
                connect_sources += f' {configuration.backend_url}'
                form_sources = "'none'"
            response.headers['Content-Security-Policy'] = (
                "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                f"connect-src {connect_sources}; "
                f"object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action {form_sources}"
            )
            return response

        if configuration.organisation_logo_path is not None:

            @application.server.get('/branding/logo.png')
            def organisation_logo() -> Response:
                """
                Serve only the configured private logo, never caller-selected files.

                :return: Operator-provided PNG with no exposed filesystem path.
                """
                return send_file(
                    configuration.organisation_logo_path.resolve(), mimetype='image/png'
                )

        return application

    @staticmethod
    def run() -> None:
        """
        Serve the standalone GUI with the platform's WSGI server.
        """
        configuration = GuiConfiguration()
        application = GuiApplication.create_application(configuration).server
        if platform == 'win32':
            from waitress import serve

            serve(application, host=configuration.host, port=configuration.port, threads=4)
            return

        from .gui_server import GuiServer

        GuiServer(application, configuration).run()
