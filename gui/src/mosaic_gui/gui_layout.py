import dash_bootstrap_components as dbc
from dash import dcc, html

from .catalogue_view import catalogue_layout
from .gui_configuration import GuiConfiguration


class GuiLayout:
    def __init__(self, configuration: GuiConfiguration) -> None:
        """
        Bind the Bootstrap workspace shell to safe public GUI configuration.

        :param configuration: Backend origin and optional private branding dimensions.
        """
        self._configuration = configuration

    def create_corporate_layout(self, label: str | None, logout_token: str | None) -> html.Div:
        """
        Show Single Sign-On using the existing branded shell.

        :param label Optional account label when signed in.
        :param logout_token Form token for ending the current browser session.

        :return Single Sign-On or session confirmation screen.
        """
        if logout_token is None:
            controls = [
                html.H2('Sign in to your workspace'),
                self._single_sign_on_button(),
            ]
        else:
            controls = [
                html.H2('Signed in'),
                *([html.P(label, className='text-muted')] if label else []),
                self._sign_out_form(
                    logout_token, dbc.Button('Sign out', color='primary', type='submit', className='w-100'),
                ),
            ]
        return html.Div([
            self._header(),
            html.Main(self._sign_in_screen(controls), className='page-main'),
        ])

    @staticmethod
    def _single_sign_on_button() -> dbc.Button:
        """
        Open the Dash sign-in endpoint in the browser.

        :return Single Sign-On link styled as the primary action.
        """
        return dbc.Button(
            'Sign in with Single Sign-On', href='/auth/login',
            color='primary', className='w-100 sign-in-button', external_link=True,
        )

    @staticmethod
    def _sign_out_form(logout_token: str, button: dbc.Button) -> html.Form:
        """
        Submit a protected Dash logout without browser scripting.

        :param logout_token Session-specific token for the sign-out form.
        :param button Sign-out button displayed in the form.

        :return Native form posting to the frontend.
        """
        return html.Form(
            [dcc.Input(type='hidden', name='logout_token', value=logout_token), button],
            action='/auth/logout', method='post',
        )

    def _header(self, label: str | None = None, logout_token: str | None = None) -> html.Header:
        """
        Build the shared workspace branding and account header.

        :param label Optional display label from the Dash session.
        :param logout_token Session-specific token for the sign-out form.

        :return Branded header with account controls.
        """
        logo = html.Img(src='/assets/tangram.svg', alt='', className='mosaic-symbol')
        organisation_logo = (
            []
            if self._configuration.organisation_logo_path is None
            else [
                html.Img(
                    src='/branding/logo.png',
                    alt='Organisation logo',
                    className='organisation-logo',
                    style={
                        'maxWidth': f'{self._configuration.organisation_logo_width}px',
                        'maxHeight': f'{self._configuration.organisation_logo_height}px',
                    },
                )
            ]
        )
        account_controls = []
        if self._configuration.auth_mode == 'pilot':
            account_controls = [
                html.Div(id='user-label', className='user-label'),
                dbc.Button(
                    'Sign out', id='sign-out', color='link',
                    className='sign-out-button', style={'display': 'none'},
                ),
            ]
        elif logout_token is not None:
            account_controls = [
                html.Div(label, id='user-label', className='user-label'),
                self._sign_out_form(
                    logout_token,
                    dbc.Button('Sign out', color='link', type='submit', className='sign-out-button'),
                ),
            ]
        return html.Header(
            [
                html.Div(
                    [
                        *organisation_logo,
                        *(
                            [
                                html.Span(
                                    className='brand-divider',
                                    **{'aria-hidden': 'true'},
                                )
                            ]
                            if organisation_logo
                            else []
                        ),
                        logo,
                        html.Div(
                            [
                                html.Span('MOSAIC', className='wordmark'),
                                html.Span(
                                    'Agent workspace', className='brand-caption'
                                ),
                            ]
                        ),
                    ],
                    className='brand',
                ),
                html.Div(
                    [
                        dbc.Badge(
                            'PILOT', color='light', className='pilot-badge'
                        ),
                        *account_controls,
                    ],
                    className='header-actions',
                ),
            ],
            className='workspace-header',
        )

    @staticmethod
    def _sign_in_screen(controls: list | None = None) -> html.Div:
        """
        Render the shared sign-in presentation with the selected account controls.

        :param controls Single Sign-On controls when OIDC mode is selected.

        :return Branded sign-in screen.
        """
        if controls is None:
            controls = [
                html.H2('Sign in to your workspace'),
                html.P(
                    'Use the access token provided by your administrator.',
                    className='text-muted',
                ),
                dbc.Form(
                    [
                        dbc.Label(
                            'Access token',
                            html_for='pilot-token',
                        ),
                        html.Div(id='token-input-slot'),
                        dbc.Button(
                            'Sign in',
                            id='sign-in',
                            color='primary',
                            className='w-100 sign-in-button',
                            type='submit',
                        ),
                    ],
                    id='sign-in-form',
                ),
                dbc.Alert(
                    id='sign-in-error',
                    color='danger',
                    is_open=False,
                    className='mt-3',
                ),
                html.P(
                    'Your token is exchanged for a protected browser cookie.',
                    className='sign-in-note',
                ),
            ]
        return html.Div(
            [
                html.Section(
                    [
                        html.H1(
                            [
                                'Intelligence,',
                                html.Br(),
                                html.Span('orchestrated.'),
                            ]
                        ),
                    ],
                    className='login-introduction',
                ),
                dbc.Card(
                    dbc.CardBody(
                        [
                            html.Img(
                                src='/assets/tangram.svg',
                                alt='',
                                className='sign-in-symbol',
                            ),
                            *controls,
                            html.P(
                                'Built on Ada',
                                className='foundation-credit',
                            ),
                        ]
                    ),
                    className='sign-in-card',
                ),
            ],
            id='login-screen',
            className='login-screen',
        )

    def create_layout(self, label: str | None = None, logout_token: str | None = None) -> html.Div:
        """
        Create sign-in and workspace controls; browser-only code owns interaction state.

        :param label Optional account label from the Dash session.
        :param logout_token Session-specific token for the sign-out form.

        :return Accessible Bootstrap-based MOSAIC page.
        """
        oidc = self._configuration.apigee_base_url is not None
        sign_in_controls = None
        if oidc:
            sign_in_controls = [
                html.H2('Sign in to your workspace'),
                self._single_sign_on_button(),
                dbc.Alert(id='sign-in-error', color='danger', is_open=False, className='mt-3'),
            ]
        return html.Div(
            [
                self._header(label, logout_token),
                html.Nav(
                    [
                        html.Button('Chat', id='show-chat', type='button'),
                        html.Button('Skills', id='show-skill-browser', type='button'),
                        html.Button('Catalogue', id='show-catalogue', type='button'),
                    ],
                    id='workspace-navigation',
                    className='workspace-navigation',
                    **{'aria-label': 'Workspace'},
                ),
                html.Main(
                    [
                        self._sign_in_screen(sign_in_controls),
                        html.Div(
                            [
                                html.Aside(
                                    [
                                        html.Div(
                                            [
                                                html.H2('Conversations'),
                                                dbc.Button(
                                                    'Hide',
                                                    id='history-toggle',
                                                    color='link',
                                                    size='sm',
                                                    title='Hide conversations',
                                                ),
                                            ],
                                            className='panel-heading',
                                        ),
                                        dbc.Button(
                                            '+ New conversation',
                                            id='new-conversation',
                                            color='primary',
                                            outline=True,
                                            className='new-conversation-button',
                                        ),
                                        html.Div(
                                            id='conversation-list',
                                            className='conversation-list',
                                        ),
                                        html.Div(
                                            'History stays with your account.',
                                            className='panel-footer',
                                        ),
                                    ],
                                    id='history-panel',
                                    className='history-panel',
                                ),
                                html.Div(
                                    id='history-resizer',
                                    className='panel-resizer',
                                    role='separator',
                                    tabIndex=0,
                                    **{
                                        'aria-label': 'Resize conversations panel',
                                        'aria-orientation': 'vertical',
                                        'aria-valuemin': 200,
                                        'aria-valuemax': 380,
                                        'aria-valuenow': 250,
                                    },
                                ),
                                html.Section(
                                    [
                                        html.Div(
                                            [
                                                html.Div(
                                                    [
                                                        dbc.Button(
                                                            [
                                                                html.Span(
                                                                    '▤',
                                                                    **{
                                                                        'aria-hidden': 'true'
                                                                    },
                                                                ),
                                                                html.Span(
                                                                    'Show Conversations',
                                                                    className='visually-hidden',
                                                                ),
                                                            ],
                                                            id='history-show',
                                                            className='panel-show',
                                                            title='Show Conversations',
                                                            color='link',
                                                            size='sm',
                                                            style={'display': 'none'},
                                                        ),
                                                        html.H1(
                                                            'New conversation',
                                                            id='conversation-title',
                                                        ),
                                                    ],
                                                    className='conversation-heading',
                                                ),
                                                html.Div(
                                                    [
                                                        dbc.Badge(
                                                            'Ready',
                                                            id='conversation-state',
                                                            color='success',
                                                            className='state-badge',
                                                        ),
                                                        dbc.Button(
                                                            [
                                                                html.Span(
                                                                    '◈',
                                                                    **{
                                                                        'aria-hidden': 'true'
                                                                    },
                                                                ),
                                                                html.Span(
                                                                    'Show Current Skills',
                                                                    className='visually-hidden',
                                                                ),
                                                            ],
                                                            id='skills-show',
                                                            className='panel-show',
                                                            title='Show Current Skills',
                                                            color='link',
                                                            size='sm',
                                                            style={'display': 'inline-block'},
                                                        ),
                                                    ],
                                                    className='conversation-tools',
                                                ),
                                            ],
                                            className='conversation-toolbar',
                                        ),
                                        dbc.Alert(
                                            id='workspace-alert',
                                            color='warning',
                                            is_open=False,
                                            className='workspace-alert',
                                        ),
                                        html.Div(
                                            [
                                                html.Span(
                                                    className='spinner-border spinner-border-sm',
                                                    **{'aria-hidden': 'true'},
                                                ),
                                                html.Div(
                                                    [
                                                        html.Div(
                                                            id='invocation-skills',
                                                            className='invocation-skills',
                                                        ),
                                                        html.Div(
                                                            id='invocation-stage',
                                                            role='status',
                                                            **{'aria-live': 'polite'},
                                                        ),
                                                    ],
                                                    className='invocation-description',
                                                ),
                                                html.Span(
                                                    id='invocation-elapsed',
                                                    className='invocation-elapsed',
                                                    title='Elapsed request time; not a backend heartbeat.',
                                                    **{'aria-live': 'off'},
                                                ),
                                            ],
                                            id='invocation-activity',
                                            className='invocation-activity',
                                            style={'display': 'none'},
                                        ),
                                        html.Div(
                                            [
                                                html.Div(id='message-transcript'),
                                                html.Div(
                                                    [
                                                        html.Img(
                                                            src='/assets/tangram.svg',
                                                            alt='',
                                                            className='welcome-symbol',
                                                        ),
                                                        html.H2('What would you like to work on?'),
                                                        html.P(
                                                            'Ask a question or describe your Goal. MOSAIC brings '
                                                            'together your assigned Skills and the capabilities they need.'
                                                        ),
                                                        html.Div(
                                                            'Open Current Skills to see what is available. '
                                                            'You can read earlier conversations or start something new.',
                                                            className='welcome-hint',
                                                        ),
                                                    ],
                                                    className='welcome',
                                                ),
                                            ],
                                            id='messages',
                                            className='messages',
                                            **{
                                                'aria-live': 'polite',
                                                'aria-relevant': 'additions text',
                                            },
                                        ),
                                        html.Div(
                                            [
                                                dbc.Textarea(
                                                    id='message-input',
                                                    placeholder='What would you like to work on?',
                                                    rows=2,
                                                    className='message-input',
                                                ),
                                                html.Div(
                                                    [
                                                        html.Span(
                                                            'Enter to send · Shift+Enter for a new line',
                                                            className='composer-hint',
                                                        ),
                                                        html.Div(
                                                            [
                                                                dbc.Button(
                                                                    'Stop',
                                                                    id='stop-stream',
                                                                    color='danger',
                                                                    outline=True,
                                                                    size='sm',
                                                                    style={
                                                                        'display': 'none'
                                                                    },
                                                                ),
                                                                dbc.Button(
                                                                    'Send',
                                                                    id='send-message',
                                                                    color='primary',
                                                                ),
                                                            ],
                                                            className='composer-actions',
                                                        ),
                                                    ],
                                                    className='composer-bottom',
                                                ),
                                                html.P(
                                                    'MOSAIC can make mistakes. Validate important information.',
                                                    className='composer-disclaimer',
                                                ),
                                            ],
                                            id='composer',
                                            className='composer',
                                        ),
                                    ],
                                    className='conversation-panel',
                                ),
                                html.Div(
                                    id='skills-resizer',
                                    className='panel-resizer',
                                    style={'display': 'none'},
                                    role='separator',
                                    tabIndex=0,
                                    **{
                                        'aria-label': 'Resize Skills panel',
                                        'aria-orientation': 'vertical',
                                        'aria-valuemin': 220,
                                        'aria-valuemax': 420,
                                        'aria-valuenow': 290,
                                    },
                                ),
                                html.Aside(
                                    [
                                        html.Div(
                                            [
                                                html.H2('Current Skills'),
                                                dbc.Button(
                                                    'Hide',
                                                    id='skills-toggle',
                                                    color='link',
                                                    size='sm',
                                                    title='Hide Current Skills',
                                                ),
                                            ],
                                            className='panel-heading',
                                        ),
                                        html.Div(
                                            html.Span(id='skill-count'),
                                            className='skill-summary',
                                        ),
                                        html.Div(
                                            id='skills-list', className='skills-list'
                                        ),
                                        html.Div(
                                            'Skill changes apply to the next Goal.',
                                            className='panel-footer',
                                        ),
                                    ],
                                    id='skills-panel',
                                    className='skills-panel',
                                    style={'display': 'none'},
                                ),
                            ],
                            id='workspace-screen',
                            className='workspace-screen',
                        ),
                        self._skill_browser(),
                        catalogue_layout(),
                    ],
                    id='workspace-main',
                    className='page-main',
                ),
                dcc.Store(id='conversation-row-ids', storage_type='memory'),
                dcc.Store(id='conversation-sidebar-view', storage_type='memory'),
                dcc.Store(id='conversation-action-result', storage_type='memory'),
                dcc.Store(id='composer-action-result', storage_type='memory'),
                dcc.Store(id='transcript-render-request', storage_type='memory'),
                dcc.Store(id='transcript-render-result', storage_type='memory'),
                dcc.Store(id='transcript-render-applied', storage_type='memory'),
                dcc.Store(id='skill-editor-event', storage_type='memory'),
                dcc.Store(id='skill-editor-state', storage_type='memory'),
                dcc.Store(id='skill-workspace-busy', storage_type='memory'),
                dcc.Store(id='saved-skill-view', storage_type='memory'),
                dcc.Store(id='invocation-skill-view', storage_type='memory'),
                dcc.Store(id='skill-action-result', storage_type='memory'),
            ],
            id='mosaic-root',
            **{
                'data-backend-url': '' if oidc else self._configuration.backend_url,
                'data-auth-mode': 'oidc' if oidc else 'pilot',
                'data-signed-in': 'false',
                'data-workspace-view': 'chat',
            },
        )

    def _skill_browser(self) -> html.Section:
        """
        Build the paged Skill browser and persistent selection panel.

        :return: Skills view for signed-in workspace users.
        """
        return html.Section(
            [
                html.H1('Skills Marketplace'),
                html.P(
                    'Choose the Skills available to your workspace. Changes apply to the next Goal.',
                    className='browser-description',
                ),
                html.Div(
                    [
                        html.Div(
                            [
                                html.Label(
                                    'Search Skills',
                                    htmlFor='skill-search',
                                    className='visually-hidden',
                                ),
                                dcc.Input(
                                    id='skill-search',
                                    type='search',
                                    value='',
                                    debounce=0.25,
                                    maxLength=200,
                                    placeholder='Search Skills',
                                    className='form-control form-control-sm',
                                ),
                                html.Div(
                                    id='skill-browser-path', className='browser-path'
                                ),
                            ],
                            className='browser-toolbar',
                        ),
                        dbc.Alert(
                            id='skill-editor-alert',
                            color='warning',
                            is_open=False,
                            className='m-2',
                        ),
                        html.Div(
                            [
                                html.Div(
                                    id='skill-browser-columns',
                                    className='browser-columns',
                                ),
                                html.Aside(
                                    [
                                        html.H2(
                                            'Current Skills',
                                            id='current-skills-heading',
                                        ),
                                        html.Div(
                                            id='current-skills',
                                            className='browser-list',
                                        ),
                                    ],
                                    className='browser-column selected-panel',
                                    **{'aria-labelledby': 'current-skills-heading'},
                                ),
                            ],
                            className='browser-content',
                        ),
                        html.Div(
                            [
                                html.Strong(id='skill-selection-count', role='status'),
                                html.Span(
                                    id='skill-save-status',
                                    className='browser-status me-auto',
                                    role='status',
                                ),
                                dbc.Button(
                                    'Discard changes',
                                    id='cancel-skills',
                                    color='link',
                                    size='sm',
                                ),
                                dbc.Button(
                                    'Save Skills',
                                    id='save-skills',
                                    color='primary',
                                    size='sm',
                                ),
                            ],
                            className='browser-footer',
                        ),
                    ],
                    className='skill-browser',
                ),
            ],
            id='skill-editor',
            className='skill-browser-screen',
        )
