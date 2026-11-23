import json

import dash_bootstrap_components as dbc
from dash import ALL, Input, Output, State, ctx, dcc, html, no_update


def catalogue_layout():
    """
    Build the read-only Catalogue tab with a shared browser for both directions.

    :return The Catalogue panel and its browser-memory stores.
    """
    return html.Section([
        html.Div([
            html.H1('Catalogue'),
            html.Small(id='catalogue-revision'),
        ], className='catalogue-title'),
        html.Div([
            dbc.RadioItems(
                id='catalogue-mode', value='capabilities',
                options=[
                    {'label': 'Capabilities', 'value': 'capabilities'},
                    {'label': 'Skills', 'value': 'skills'},
                ],
                className='catalogue-mode', inline=True, name='catalogue-mode',
            ),
            html.Label('Search catalogue', htmlFor='catalogue-query', className='visually-hidden'),
            dcc.Input(
                id='catalogue-query', type='search', maxLength=200,
                placeholder='Search capabilities', value='', debounce=0.3,
                className='form-control',
            ),
            html.Div(dbc.Checklist(
                id='catalogue-filter',
                options=[{'label': 'No skill references', 'value': 'unreferenced'}],
                value=[],
            ), id='catalogue-filter-container'),
        ], className='catalogue-toolbar'),
        html.Div(id='catalogue-load-status', className='catalogue-load-status', role='status'),
        html.Div([
            html.Section(id='catalogue-domains'),
            html.Section(id='catalogue-inventory'),
            html.Section([
                html.Div(id='catalogue-summary', **{'data-selection': ''}),
                html.Div(id='catalogue-references'),
            ], className='catalogue-detail'),
        ], id='catalogue-browser', className='catalogue-browser', **{'aria-busy': 'false'}),
        dcc.Store(id='catalogue-state'),
        dcc.Store(id='catalogue-result'),
        dcc.Store(id='catalogue-request-dispatched'),
    ], className='catalogue-screen', **{'aria-label': 'Catalogue'})


def register_catalogue(application):
    """
    Connect native Dash controls to the browser's authenticated API transport.

    :param application Dash application serving the workspace.
    """
    application.callback(
        Output('catalogue-state', 'data'),
        Output('catalogue-mode', 'value'),
        Output('catalogue-query', 'value'),
        Output('catalogue-filter', 'value'),
        Input('mosaic-root', 'data-signed-in'),
        Input('mosaic-root', 'data-workspace-view'),
        Input('catalogue-mode', 'value'),
        Input('catalogue-query', 'value'),
        Input('catalogue-filter', 'value'),
        Input({'type': 'catalogue-control', 'action': ALL, 'value': ALL}, 'n_clicks_timestamp'),
        State('catalogue-state', 'data'),
        State('catalogue-result', 'data'),
        prevent_initial_call=True,
    )(_navigate)
    application.callback(
        Output('catalogue-domains', 'children'),
        Output('catalogue-inventory', 'children'),
        Output('catalogue-summary', 'children'),
        Output('catalogue-summary', 'data-selection'),
        Output('catalogue-references', 'children'),
        Output('catalogue-load-status', 'children'),
        Output('catalogue-browser', 'aria-busy'),
        Output('catalogue-revision', 'children'),
        Output('catalogue-filter-container', 'hidden'),
        Output('catalogue-query', 'placeholder'),
        Input('catalogue-state', 'data'),
        Input('catalogue-result', 'data'),
        State('catalogue-summary', 'data-selection'),
    )(_render)
    application.clientside_callback(
        """
        function(state, view) {
            window.mosaicCatalogueRequest?.(view === "catalogue" ? state : null);
            return window.dash_clientside.no_update;
        }
        """,
        Output('catalogue-request-dispatched', 'data'),
        Input('catalogue-state', 'data'),
        Input('mosaic-root', 'data-workspace-view'),
        prevent_initial_call=True,
    )


def _navigate(signed_in, view, mode, query, filters, timestamps, previous, result):
    """
    Apply one browse action and describe the next page to request.

    :param signed_in Whether the workspace has an authenticated user.
    :param view Active workspace tab.
    :param mode Selected browsing direction.
    :param query Search field value.
    :param filters Active filters.
    :param timestamps Click timestamps for rendered buttons.
    :param previous Previous browser state.
    :param result Most recently received page.

    :return Browser state and any programmatically updated controls.
    """
    unchanged = (no_update,) * 4
    if signed_in != 'true':
        return None, 'capabilities', '', []
    if view != 'catalogue':
        return unchanged
    if previous is None:
        return {'params': {'mode': 'capabilities'}, 'sequence': 1, 'last_click': -1}, 'capabilities', '', []

    params = previous['params'].copy()
    trigger = ctx.triggered_id
    if trigger in ('catalogue-mode', 'catalogue-query', 'catalogue-filter'):
        search = (query or '').strip()
        unreferenced = mode == 'capabilities' and 'unreferenced' in (filters or [])
        if (mode, search, unreferenced) == (
            params['mode'], params.get('q', ''), params.get('unreferenced', False),
        ):
            return unchanged
        new_params = {'mode': mode}
        if search:
            new_params['q'] = search
        if trigger == 'catalogue-filter' and 'domain' in params:
            new_params['domain'] = params['domain']
        if unreferenced:
            new_params['unreferenced'] = True
        return {**previous, 'params': new_params, 'sequence': previous['sequence'] + 1}, *unchanged[1:]
    if not isinstance(trigger, dict):
        return unchanged

    timestamp = ctx.triggered[0]['value']
    if timestamp is None or timestamp <= previous['last_click']:
        return unchanged

    action, value = trigger['action'], trigger['value']
    next_controls = unchanged[1:]
    if action == 'domain':
        params = {key: params[key] for key in ('mode', 'q', 'unreferenced') if key in params}
        if value:
            params['domain'] = value
    elif action in ('select', 'page'):
        params.pop('reference_domain', None)
        params.pop('reference_offset', None)
        if action == 'select':
            params['selected'] = value
        else:
            params.pop('selected', None)
            params['offset'] = int(value)
    elif action in ('reference-domain', 'reference-page'):
        selected = ((result or {}).get('data') or {}).get('selected')
        if not selected or result.get('request') != previous:
            return unchanged
        params['selected'] = selected['id']
        if action == 'reference-page':
            params['reference_offset'] = int(value)
        else:
            params.pop('reference_offset', None)
            params.pop('reference_domain', None)
            if value:
                params['reference_domain'] = value
    elif action in ('open-skill', 'open-capability'):
        target_mode = 'skills' if action == 'open-skill' else 'capabilities'
        params = {'mode': target_mode, 'selected': value}
        next_controls = (target_mode, '', [])
    return {
        'params': params, 'sequence': previous['sequence'] + 1, 'last_click': timestamp,
    }, *next_controls


def _button(action, value, children, *, active=None, class_name='catalogue-row'):
    """
    Render a native button for catalogue navigation.

    :param action Navigation action.
    :param value Action target.
    :param children Button contents.
    :param active Optional selection state.
    :param class_name Classes applied to the button.

    :return A Dash button.
    """
    return html.Button(
        children, id={'type': 'catalogue-control', 'action': action, 'value': value},
        type='button', className=class_name,
        **({} if active is None else {'aria-pressed': str(active).lower()}),
    )


def _label(value):
    """
    Format a domain or catalogue identifier for display.

    :param value Domain or identifier.

    :return Readable name.
    """
    if value == '~':
        return 'Ungrouped'
    return value.replace('-', ' ').replace('.', ' ').capitalize()


def _paging(action, page):
    """
    Render previous and next controls for a page of results.

    :param action Navigation action for the page.
    :param page Page offsets and counts returned by the API.

    :return Page controls when more than one page is available.
    """
    offset, limit, total = page['offset'], page['limit'], page['total']
    if total <= limit:
        return None
    button_class = 'btn btn-sm btn-outline-primary'
    return html.Div([
        _button(action, str(max(0, offset - limit)), 'Previous', class_name=button_class)
        if offset else html.Button('Previous', disabled=True, className=button_class),
        html.Span(f'{offset + 1:,}–{min(offset + limit, total):,} of {total:,}'),
        _button(action, str(offset + limit), 'Next', class_name=button_class)
        if offset + limit < total else html.Button('Next', disabled=True, className=button_class),
    ], className='catalogue-paging')


def _endpoint_row(endpoint):
    """
    Show an MCP server address and the aliases users can enter to select it.

    :param endpoint Server address and routing metadata.

    :return One endpoint entry for the binding.
    """
    mode = endpoint['routing_mode']
    aliases = endpoint.get('target_aliases', ())
    selector = endpoint.get('target_argument_name')
    details = []
    if aliases:
        details.extend([
            html.Dt('Alias' if len(aliases) == 1 else 'Aliases'),
            html.Dd(html.Code(', '.join(aliases))),
        ])
    if selector:
        details.extend([html.Dt('Tool selector'), html.Dd(html.Code(selector))])
    return html.Li([
        html.Div([
            html.Strong(endpoint['name']),
            html.Small('No target required' if mode == 'target_independent' else _label(mode.replace('_', ' '))),
        ], className='catalogue-endpoint-heading'),
        html.Code(endpoint['url']),
        html.Dl(details, className='catalogue-endpoint-routing') if details else None,
    ])


def _binding_details(binding):
    """
    Render one tool binding as compact argument mappings and result settings.

    :param binding Read-only configuration projected by the catalogue API.

    :return Components describing the binding.
    """
    contents = [
        html.Dl([
            html.Dt('Priority'), html.Dd(binding['priority']),
            html.Dt('Access'), html.Dd('Read-only' if binding['read_only'] else 'May write'),
        ]),
    ]
    endpoints = binding.get('endpoints', ())
    if endpoints:
        contents.append(html.Details([
            html.Summary(f'MCP endpoints ({len(endpoints)})'),
            html.Ul([_endpoint_row(endpoint) for endpoint in endpoints], className='catalogue-endpoint-list'),
        ], className='catalogue-endpoints'))
    if binding['arguments']:
        arguments = []
        for argument in binding['arguments']:
            inputs = ', '.join(argument['semantic_argument_names'])
            source = argument['source']
            template = argument.get('value_template')
            if source == 'fixed':
                mapping = [
                    html.Code(json.dumps(argument['fixed_value'], ensure_ascii=False))
                    if 'fixed_value' in argument else 'Fixed value'
                ]
            elif source == 'template':
                mapping = ['Template ', html.Code(template)] if template else [
                    'Template from ', html.Code(inputs),
                ]
            else:
                mapping = [html.Code(inputs)]
            if source == 'fixed':
                notes = ['Set by configuration']
            else:
                notes = ['Required' if argument['required'] else 'Optional']
                if source == 'template' and template:
                    notes.append('Inputs: ' + inputs)
            patterns = argument.get('semantic_argument_patterns', {})
            examples = argument.get('pattern_examples', {})
            other_inputs = [name for name in argument['validated_inputs'] if name not in patterns]
            if other_inputs:
                notes.append('Validates ' + ', '.join(other_inputs))
            validation = []
            for name, pattern in patterns.items():
                if samples := examples.get(name):
                    validation.append(html.Small([
                        'Examples for ', html.Code(name),
                        *[html.Code(sample, className='catalogue-regex-example') for sample in samples],
                    ]))
                validation.append(html.Small([html.Code(name), ' matches ', html.Code(pattern)]))
            arguments.append(html.Div([
                html.Dt(html.Code(argument['tool_argument_name'])),
                html.Dd([
                    *mapping,
                    html.Small(' · '.join(notes)),
                    *validation,
                ]),
            ]))
        contents.extend([
            html.H4('Tool arguments'),
            html.Dl(arguments, className='catalogue-argument-mappings'),
        ])
    result = binding['result']
    if result is not None:
        source = _label(result['content_source'].replace('_', ' '))
        if result['content_media_type']:
            source += f' · {result["content_media_type"]} · Block {result["content_block_index"]}'
        processing = [
            html.Dt('Source'), html.Dd(source),
            html.Dt('Selection'), html.Dd(html.Code(result['json_pointer']) if result['json_pointer'] else 'Entire content'),
            html.Dt('Operation'), html.Dd(_label(result['operation'])),
            html.Dt('Output field'), html.Dd(html.Code(result['output_field'])),
        ]
        if result['evidence_tool_argument_names']:
            processing.extend([
                html.Dt('Included arguments'),
                html.Dd(html.Code(', '.join(result['evidence_tool_argument_names']))),
            ])
        processing.extend([
            html.Dt('Response limit'), html.Dd(f'{result["maximum_response_characters"]:,} characters'),
            html.Dt('Collection limit'), html.Dd(f'{result["maximum_collection_items"]:,} items'),
        ])
        contents.extend([html.H4('Result processing'), html.Dl(processing)])
    return contents


def _configuration(item):
    """
    Provide an expandable view of the selected capability's bindings.

    :param item Selected capability and its binding metadata.

    :return An initially expanded configuration section.
    """
    bindings = item['bindings']
    count = len(bindings)
    sections = []
    for binding in bindings:
        title = [html.Code(binding['provider_type']), ' / ', html.Code(binding['tool_name'])]
        settings = _binding_details(binding)
        if count == 1:
            sections.extend([html.H4(title), *settings])
        else:
            sections.append(html.Details([html.Summary(title), *settings], className='catalogue-binding'))
    return html.Details([
        html.Summary([
            'Configuration',
            html.Small(f'{count} tool binding' + ('' if count == 1 else 's')),
        ]),
        html.Div(sections, className='catalogue-configuration-body'),
    ], className='catalogue-configuration', key=item['id'], open=True)


def _summary(item, mode):
    """
    Show the selected item's metadata and configuration.

    :param item Selected metadata.
    :param mode Catalogue browsing direction.

    :return Summary components that stay mounted while references refresh.
    """
    if item is None:
        return [html.P('Choose a matching item to see its details.')]
    capabilities = mode == 'capabilities'
    key = item['id']
    contents = [
        html.H2(html.Code(key)),
        html.P(item['description']),
    ]
    if capabilities and item['inputs']:
        contents.append(html.Dl([
            html.Dt('Semantic inputs'), html.Dd(', '.join(item['inputs'])),
        ]))
    if capabilities and item.get('bindings'):
        contents.append(_configuration(item))
    return contents


def _references(item, params):
    """
    Render reference rows and controls for the selected item.

    :param item Selected metadata and its reference page.
    :param params Active browse parameters.

    :return The reference heading, filters and paged rows.
    """
    if item is None:
        return []
    capabilities = params['mode'] == 'capabilities'
    heading = 'Referencing skills' if capabilities else 'Declared capabilities'
    contents = [html.H3(f'{heading} ({item["reference_count"]:,})')]
    if not item['reference_count']:
        message = 'No skills reference this capability.' if capabilities else 'This skill declares no capabilities.'
        return [*contents, html.P(message)]

    if capabilities:
        domain = params.get('reference_domain', '')
        domains = [('', item['reference_count']), *item['reference_domains'].items()]
        contents.append(html.Fieldset([
            html.Legend('Filter by skill domain'),
            html.Div([
                _button(
                    'reference-domain', key,
                    [_label(key) if key else 'All skill domains', html.Span(f'{count:,}')],
                    active=key == domain, class_name='catalogue-domain-filter',
                )
                for key, count in domains
            ], className='catalogue-domain-filters'),
        ], className='catalogue-reference-filter'))
    page = item['references']
    requirement_heading = None
    for reference in page['items']:
        requirement = 'Required' if reference['required'] else 'Optional'
        if not capabilities and requirement != requirement_heading:
            contents.append(html.H4(requirement))
            requirement_heading = requirement
        key = reference['id']
        if reference['defined']:
            label = [html.Strong(html.Code(key))]
            if capabilities:
                label.append(html.Small(requirement))
            contents.append(_button(
                'open-skill' if capabilities else 'open-capability', key, label,
            ))
        else:
            contents.append(html.Div([html.Code(key), html.Small('Missing definition')], className='catalogue-row catalogue-warning'))
    contents.append(_paging('reference-page', page))
    return contents


def _render(state, result, previous_selection):
    """
    Render the visible page only when the response matches the latest request.

    :param state Current navigation state.
    :param result Latest response from the authenticated browser client.
    :param previous_selection Identity of the mounted summary.

    :return Catalogue panes, busy state, revision and search controls.
    """
    params = (state or {}).get('params', {'mode': 'capabilities'})
    mode = params['mode']
    settings = (mode == 'skills', f'Search {mode}')
    if state is None:
        return [], [], [], '', [], None, 'false', '', *settings
    panes = (no_update,) * 5
    if not result or result['request'] != state:
        status = 'Loading catalogue…' if not previous_selection else None
        return *panes, status, 'true', no_update, *settings
    if result.get('error'):
        status = html.Div([
            html.P(result['error'], role='alert'),
            _button('retry', '', 'Try again', class_name='btn btn-outline-primary btn-sm'),
        ])
        return *panes, status, 'false', no_update, *settings

    data = result['data']
    domain = params.get('domain', '')
    inventory = data['inventory']
    selected = data['selected']
    singular = 'skill' if mode == 'skills' else 'capability'
    count = inventory['total']
    domains = data['domains']
    if domain and domain not in domains:
        domains = {**domains, domain: 0}
    domains_pane = [
        html.H2('Domains'),
        html.Div([
            _button('domain', '', ['All domains', html.Span(f'{data["total"]:,}')], active=not domain),
            *[_button('domain', key, [_label(key), html.Span(f'{total:,}')], active=key == domain)
              for key, total in domains.items()],
        ], className='catalogue-scroll'),
    ]
    rows = []
    for item in inventory['items']:
        key = item['id']
        references = item['reference_count']
        label = ('skill' if references == 1 else 'skills') if mode == 'capabilities' else (
            'capability' if references == 1 else 'capabilities'
        )
        rows.append(_button('select', key, [
            html.Strong(html.Code(key)),
            html.Small(f'{references:,} {label}', className='catalogue-warning' if not references else ''),
        ], active=key == (selected or {}).get('id')))
    inventory_pane = [
        html.H2([
            _label(domain) if domain else 'All domains',
            html.Small(f'{count:,} {singular if count == 1 else mode}'),
        ]),
        html.Div(rows or html.P('No matches.', className='catalogue-status'), className='catalogue-scroll'),
        _paging('page', inventory),
    ]
    selected_id = selected['id'] if selected else ''
    selection = f'{data["revision"]}:{mode}:{selected_id}'
    summary = no_update if selection == previous_selection else _summary(selected, mode)
    return (
        domains_pane, inventory_pane, summary, selection, _references(selected, params),
        None, 'false', f'Git revision {data["revision"][:12]}', *settings,
    )
