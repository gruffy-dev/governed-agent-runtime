import re
import unittest
from datetime import UTC, datetime
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from mosaic.backend import Backend
from mosaic.models.identity.browser_access_configuration import BrowserAccessConfiguration
from mosaic.components.api.user_workspace_api import UserWorkspaceApi
from mosaic.components.identity.pilot_user_administration_service import PilotUserAdministrationService
from mosaic.components.persistence.mosaic_database import MosaicDatabase
from mosaic.components.persistence.user_access_repository import UserAccessRepository
from mosaic.components.persistence.workspace_service import WorkspaceService
from mosaic.models.capabilities.capability_runtime_snapshot import CapabilityRuntimeSnapshot
from mosaic.models.identity.pilot_administration_configuration import PilotAdministrationConfiguration
from mosaic.models.identity.pilot_authentication_configuration import PilotAuthenticationConfiguration
from mosaic.models.mosaic_database_configuration import MosaicDatabaseConfiguration
from mosaic.models.skills.skill import Skill
from mosaic.models.skills.skill_catalogue_group import SkillCatalogueGroup
from mosaic.models.skills.skill_catalogue_snapshot import SkillCatalogueSnapshot


class TestUserWorkspaceApi(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        configuration = MosaicDatabaseConfiguration(
            database_path=Path(self.directory.name) / 'mosaic.db'
        )
        runtime = self._capability_runtime()
        shared_name = runtime.capabilities[0].name
        self.snapshot = SkillCatalogueSnapshot(
            commit_sha='a' * 40,
            loaded_at=datetime.now(UTC),
            skills=tuple(
                Skill(
                    name=name,
                    version='1.0.0',
                    kind='procedural',
                    description='Synthetic description.',
                    instruction='Private synthetic instruction.',
                    required_capability_names=(shared_name,) if name == 'skill-a' else (),
                    optional_capability_names=(shared_name,) if name == 'skill-b' else (),
                )
                for name in ('skill-a', 'skill-b')
            ),
            groups=(
                SkillCatalogueGroup(
                    group_id='synthetic-domain', skill_ids=('skill-a', 'skill-b')
                ),
                SkillCatalogueGroup(
                    group_id='synthetic-domain/first-function', skill_ids=('skill-a',)
                ),
                SkillCatalogueGroup(group_id='other-domain', skill_ids=('skill-b',)),
            ),
            capability_runtime_snapshot=runtime,
        )
        self.application = Backend.create_application(
            ada_app_factory=FastAPI,
            database_configuration=configuration,
            pilot_administration_configuration=PilotAdministrationConfiguration(
                enabled=False
            ),
            pilot_authentication_configuration=PilotAuthenticationConfiguration(
                mode='local', secure_cookie=False
            ),
            skill_catalogue_snapshot=self.snapshot,
            browser_access_configuration=BrowserAccessConfiguration(
                allowed_origins=('http://127.0.0.1:8050',)
            ),
        )
        self.database = MosaicDatabase(configuration)
        self.addCleanup(self.database.dispose)
        self.administration = PilotUserAdministrationService(
            self.database, self.snapshot
        )
        self.user_a = self.administration.create_user('synthetic-user-a')
        self.user_b = self.administration.create_user('synthetic-user-b')
        with self.database.create_session() as session, session.begin():
            service = WorkspaceService(session)
            service.replace_skill_ids(
                self.user_a.user_id,
                1,
                ('skill-a', 'withdrawn-skill'),
                datetime.now(UTC),
            )
            service.replace_skill_ids(
                self.user_b.user_id, 1, ('skill-b',), datetime.now(UTC)
            )
        self.client = TestClient(self.application, raise_server_exceptions=False)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    @staticmethod
    def _capability_runtime() -> CapabilityRuntimeSnapshot:
        """
        Build an in-memory catalogue with one shared and one unreferenced capability.

        :return Validated synthetic capability runtime snapshot.
        """
        binding = {
            'provider_type': 'inventory',
            'tool_name': 'objects_list',
            'argument_bindings': [
                {
                    'tool_argument_name': 'scope',
                    'source': 'semantic',
                    'semantic_argument_names': ['scope'],
                    'semantic_argument_patterns': {'scope': 'synthetic-[a-z]+'},
                },
                {
                    'tool_argument_name': 'format',
                    'source': 'fixed',
                    'fixed_value': 'synthetic-fixed-setting',
                },
                {
                    'tool_argument_name': 'filter',
                    'source': 'template',
                    'semantic_argument_names': ['scope'],
                    'value_template': 'synthetic-filter-{scope}',
                    'required': False,
                },
            ],
            'result_binding': {
                'content_source': 'structured_content',
                'content_media_type': None,
                'content_block_index': None,
                'json_pointer': '/items',
                'operation': 'count',
                'output_field': 'object_count',
                'maximum_response_characters': 1000,
                'maximum_collection_items': 100,
            },
        }
        return CapabilityRuntimeSnapshot.model_validate({
            'schema_version': 3,
            'snapshot_id': 'synthetic-inventory',
            'targets': [
                {
                    'id': f'inventory/{name}',
                    'display_name': name.capitalize(),
                    'aliases': [f'{name}-site', f'Site {name.capitalize()}'],
                }
                for name in ('first', 'second', 'third')
            ],
            'providers': [
                {
                    'provider_name': 'inventory-mcp',
                    'provider_type': 'inventory',
                    'transport': 'streamable_http',
                    'header_strategy': 'ada_request_context',
                    'base_url': 'https://synthetic-user:synthetic-value@mcp.example.com/mcp'
                    '?setting=synthetic-query#synthetic-fragment',
                    'allowed_tool_names': ['objects_list'],
                    'routing': {'mode': 'endpoint_per_target', 'target_id': 'inventory/first'},
                },
                {
                    'provider_name': 'shared-mcp',
                    'provider_type': 'inventory',
                    'transport': 'streamable_http',
                    'header_strategy': 'ada_request_context',
                    'base_url': 'https://mcp.example.com/shared',
                    'allowed_tool_names': ['objects_list'],
                    'routing': {
                        'mode': 'shared_endpoint',
                        'target_argument_name': 'site',
                        'target_bindings': [
                            {'target_id': 'inventory/second', 'argument_value': 'synthetic-route-b'},
                            {'target_id': 'inventory/third', 'argument_value': 'synthetic-route-c'},
                        ],
                    },
                },
                {
                    'provider_name': 'unrelated-mcp',
                    'provider_type': 'inventory',
                    'transport': 'streamable_http',
                    'header_strategy': 'ada_request_context',
                    'base_url': 'https://mcp.example.com/unrelated',
                    'allowed_tool_names': ['unrelated_tool'],
                    'routing': {'mode': 'target_independent'},
                },
            ],
            'capabilities': [
                {
                    'name': name,
                    'description': f'{name.rsplit(".", 1)[-1].capitalize()} objects in scope.',
                    'provider_bindings': [binding],
                }
                for name in ('inventory.objects.count', 'inventory.objects.inspect', 'storage.objects.list')
            ],
        })

    def test_bearer_users_receive_only_owned_safe_metadata(self) -> None:
        for user, expected in ((self.user_a, 'skill-a'), (self.user_b, 'skill-b')):
            response = self.client.get(
                '/api/v1/workspace?user_id=untrusted-user',
                headers={
                    'Authorization': f'Bearer {user.plaintext_token.get_secret_value()}'
                },
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers['cache-control'], 'no-store')
            body = response.json()
            self.assertEqual(
                set(body), {'user_id', 'workspace_id', 'version', 'skills', 'withdrawn_skill_ids'}
            )
            self.assertEqual(body['user_id'], user.user_id)
            self.assertEqual(body['workspace_id'], user.workspace_id)
            self.assertEqual(body['version'], 2)
            self.assertEqual(
                [skill['skill_id'] for skill in body['skills']], [expected]
            )
            skill = body['skills'][0]
            self.assertEqual(
                set(skill),
                {'skill_id', 'display_name', 'description', 'kind', 'groups'},
            )
            self.assertEqual(
                skill['display_name'], expected.replace('-', ' ').capitalize()
            )
            self.assertEqual(skill['description'], 'Synthetic description.')
            self.assertEqual(skill['kind'], 'procedural')
            self.assertNotIn('Private synthetic instruction.', response.text)
            self.assertNotIn(user.plaintext_token.get_secret_value(), response.text)
            self.assertEqual(
                body['withdrawn_skill_ids'],
                ['withdrawn-skill'] if user is self.user_a else [],
            )
            expected_groups = (
                ['synthetic-domain', 'synthetic-domain/first-function']
                if expected == 'skill-a'
                else ['other-domain', 'synthetic-domain']
            )
            self.assertEqual(skill['groups'], expected_groups)

    def test_cookie_sign_out_and_different_user_sign_in_change_workspace(self) -> None:
        for user, skill_id in ((self.user_a, 'skill-a'), (self.user_b, 'skill-b')):
            self.assertEqual(
                self.client.post(
                    '/api/v1/auth/token',
                    json={'token': user.plaintext_token.get_secret_value()},
                ).status_code,
                204,
            )
            body = self.client.get('/api/v1/workspace').json()
            self.assertEqual(body['user_id'], user.user_id)
            self.assertEqual(
                [skill['skill_id'] for skill in body['skills']], [skill_id]
            )
            self.assertEqual(
                self.client.post(
                    '/api/v1/auth/logout', headers={'Origin': 'http://127.0.0.1:8050'}
                ).status_code,
                204,
            )
            self.assertEqual(self.client.get('/api/v1/workspace').status_code, 401)

    def test_assignment_updates_are_visible_without_restart(self) -> None:
        with self.database.create_session() as session, session.begin():
            WorkspaceService(session).replace_skill_ids(
                self.user_a.user_id, 2, ('skill-b',), datetime.now(UTC)
            )
        response = self.client.get(
            '/api/v1/workspace',
            headers={
                'Authorization': f'Bearer {self.user_a.plaintext_token.get_secret_value()}'
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['version'], 3)
        self.assertEqual(
            [skill['skill_id'] for skill in response.json()['skills']], ['skill-b']
        )

    def test_empty_and_missing_workspaces_do_not_load_catalogue(self) -> None:
        with self.database.create_session() as session, session.begin():
            WorkspaceService(session).replace_skill_ids(
                self.user_b.user_id, 2, (), datetime.now(UTC)
            )
            repository = UserAccessRepository(session)
            repository.add_user('synthetic-unassigned-user', datetime.now(UTC))
            token = token_urlsafe(32)
            repository.add_access_token(
                str(uuid4()), 'synthetic-unassigned-user', token, datetime.now(UTC)
            )
        with patch.object(
            UserWorkspaceApi,
            '_get_catalogue',
            side_effect=AssertionError('No catalogue import expected.'),
        ):
            for credential, missing in (
                (self.user_b.plaintext_token.get_secret_value(), False),
                (token, True),
            ):
                response = self.client.get(
                    '/api/v1/workspace',
                    headers={'Authorization': f'Bearer {credential}'},
                )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['skills'], [])
                self.assertEqual(response.json()['workspace_id'] is None, missing)
                self.assertEqual(response.json()['version'] is None, missing)

    def test_anonymous_disabled_and_unsupported_workspace_methods(self) -> None:
        self.assertEqual(self.client.get('/api/v1/workspace').status_code, 401)
        self.assertEqual(self.client.get('/api/v1/skills').status_code, 401)
        self.assertEqual(
            self.client.post(
                '/api/v1/workspace/skills',
                json={
                    'expected_version': 2,
                    'skill_ids': [],
                },
            ).status_code,
            401,
        )
        for method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            response = self.client.request(
                method,
                '/api/v1/workspace',
                headers={
                    'Authorization': f'Bearer {self.user_a.plaintext_token.get_secret_value()}'
                },
                json={'skills': []},
            )
            self.assertEqual(response.status_code, 405)
        self.administration.disable_user(self.user_a.user_id)
        self.assertEqual(
            self.client.post(
                '/api/v1/workspace/skills',
                headers={
                    'Authorization': f'Bearer {self.user_a.plaintext_token.get_secret_value()}'
                },
                json={'expected_version': 2, 'skill_ids': []},
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.get(
                '/api/v1/workspace',
                headers={
                    'Authorization': f'Bearer {self.user_a.plaintext_token.get_secret_value()}'
                },
            ).status_code,
            401,
        )

    def test_catalogue_browse_and_search_return_bounded_public_pages(self) -> None:
        headers = {
            'Authorization': f'Bearer {self.user_a.plaintext_token.get_secret_value()}'
        }
        path = '/api/v1/skills/catalogue'
        self.assertEqual(self.client.get(path).status_code, 401)
        self.assertEqual(
            self.client.get(path, headers=headers, params={'limit': 1}).json(),
            {'items': ['other-domain'], 'next_offset': 1},
        )
        self.assertEqual(
            self.client.get(
                path, headers=headers, params={'domain': 'synthetic-domain'}
            ).json(),
            {'items': ['first-function', '~'], 'next_offset': None},
        )
        for filters, expected in (
            ({'domain': 'synthetic-domain', 'function': '~'}, 'skill-b'),
            ({'domain': 'synthetic-domain', 'function': 'first-function'}, 'skill-a'),
            ({'q': 'FIRST function'}, 'skill-a'),
        ):
            response = self.client.get(path, headers=headers, params=filters)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers['cache-control'], 'no-store')
            self.assertEqual(
                [item['skill_id'] for item in response.json()['items']], [expected]
            )
            self.assertNotIn('Private synthetic instruction.', response.text)
        self.assertEqual(
            self.client.get(path, headers=headers, params={'limit': 101}).status_code,
            422,
        )

    def test_explorer_pages_public_references_in_both_directions(self) -> None:
        """
        Verify catalogue access, zero-reference filtering and cross-domain links.
        """
        headers = {
            'Authorization': f'Bearer {self.user_a.plaintext_token.get_secret_value()}'
        }
        path = '/api/v1/catalogue'
        self.assertEqual(self.client.get(path).status_code, 401)
        response = self.client.get(path, headers=headers, params={'limit': 1})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertNotIn('Private synthetic instruction.', response.text)
        self.assertNotIn('synthetic-value', response.text)
        self.assertNotIn('synthetic-query', response.text)
        self.assertNotIn('synthetic-fragment', response.text)
        self.assertNotIn('unrelated-mcp', response.text)
        self.assertNotIn('synthetic-route-b', response.text)
        snapshot = response.json()
        self.assertEqual(snapshot['revision'], self.snapshot.commit_sha)
        self.assertEqual(snapshot['domains'], {'inventory': 2, 'storage': 1})
        self.assertEqual(snapshot['inventory']['total'], 3)
        detail = snapshot['selected']
        self.assertNotIn('bindings', snapshot['inventory']['items'][0])
        self.assertEqual(detail['inputs'], ['scope'])
        binding, = detail['bindings']
        self.assertEqual(binding['provider_type'], 'inventory')
        self.assertEqual(binding['tool_name'], 'objects_list')
        self.assertTrue(binding['read_only'])
        self.assertEqual(binding['endpoints'], [
            {
                'name': 'inventory-mcp',
                'url': 'https://mcp.example.com/mcp',
                'routing_mode': 'endpoint_per_target',
                'target_aliases': ['first-site', 'Site First'],
                'target_argument_name': None,
            },
            {
                'name': 'shared-mcp',
                'url': 'https://mcp.example.com/shared',
                'routing_mode': 'shared_endpoint',
                'target_aliases': ['second-site', 'Site Second', 'third-site', 'Site Third'],
                'target_argument_name': 'site',
            },
        ])
        self.assertEqual(binding['result']['output_field'], 'object_count')
        self.assertEqual(binding['result']['json_pointer'], '/items')
        self.assertEqual(binding['result']['maximum_collection_items'], 100)
        self.assertEqual(
            [(argument['source'], argument['validated_inputs']) for argument in binding['arguments']],
            [('semantic', ['scope']), ('fixed', []), ('template', [])],
        )
        semantic, fixed, template = binding['arguments']
        self.assertEqual(semantic['semantic_argument_patterns'], {'scope': 'synthetic-[a-z]+'})
        examples = semantic['pattern_examples']['scope']
        self.assertEqual(len(set(examples)), 3)
        self.assertTrue(all(re.fullmatch(r'synthetic-[a-z]+', value) for value in examples))
        self.assertEqual(fixed['fixed_value'], 'synthetic-fixed-setting')
        self.assertEqual(template['value_template'], 'synthetic-filter-{scope}')
        self.assertEqual(detail['reference_count'], 2)
        self.assertEqual(detail['reference_domains'], {'other-domain': 1, 'synthetic-domain': 2})
        self.assertEqual(
            [(row['id'], row['required']) for row in detail['references']['items']],
            [('skill-a', True)],
        )
        page = self.client.get(path, headers=headers, params={
            'selected': detail['id'], 'reference_domain': 'other-domain', 'limit': 1,
        }).json()
        self.assertEqual(
            [(row['id'], row['required']) for row in page['selected']['references']['items']],
            [('skill-b', False)],
        )
        skills = self.client.get(path, headers=headers, params={
            'mode': 'skills', 'selected': 'skill-b', 'limit': 1,
        }).json()
        self.assertEqual(skills['inventory']['offset'], 1)
        self.assertEqual(skills['selected']['references']['items'], [
            {'id': 'inventory.objects.count', 'required': False, 'defined': True},
        ])
        unused = self.client.get(path, headers=headers, params={
            'unreferenced': True, 'q': 'objects inspect',
        }).json()
        self.assertEqual(
            [(item['id'], item['reference_count']) for item in unused['inventory']['items']],
            [('inventory.objects.inspect', 0)],
        )
        zero_reference_domain = self.client.get(path, headers=headers, params={'domain': 'storage'})
        self.assertEqual(zero_reference_domain.status_code, 200)
        selected = zero_reference_domain.json()['selected']
        self.assertEqual(selected['id'], 'storage.objects.list')
        self.assertEqual(selected['reference_count'], 0)
        self.assertEqual(selected['references']['items'], [])
        self.assertEqual(self.client.get(path, headers=headers, params={'limit': 101}).status_code, 422)

    def test_public_catalogue_and_cookie_save_with_origin_protection(self) -> None:
        self.assertEqual(
            self.client.post(
                '/api/v1/auth/token',
                json={
                    'token': self.user_a.plaintext_token.get_secret_value(),
                },
            ).status_code,
            204,
        )
        catalogue = self.client.get('/api/v1/skills')
        self.assertEqual(catalogue.status_code, 200)
        self.assertEqual(catalogue.headers['cache-control'], 'no-store')
        self.assertEqual(
            [skill['skill_id'] for skill in catalogue.json()], ['skill-a', 'skill-b']
        )
        self.assertNotIn('Private synthetic instruction.', catalogue.text)
        selection = {'expected_version': 2, 'skill_ids': ['skill-b']}
        self.assertEqual(
            self.client.post('/api/v1/workspace/skills', json=selection).status_code,
            403,
        )
        origin = {'Origin': 'http://127.0.0.1:8050'}
        saved = self.client.post(
            '/api/v1/workspace/skills', headers=origin, json=selection
        )
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.headers['cache-control'], 'no-store')
        self.assertEqual(saved.json()['version'], 3)
        self.assertEqual(
            [skill['skill_id'] for skill in saved.json()['skills']], ['skill-b']
        )
        self.assertEqual(self.client.get('/api/v1/workspace').json(), saved.json())
        cleared = self.client.post(
            '/api/v1/workspace/skills',
            headers=origin,
            json={
                'expected_version': 3,
                'skill_ids': [],
            },
        )
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(cleared.json()['skills'], [])
        self.assertEqual(cleared.json()['version'], 4)
        with self.database.create_session() as session:
            self.assertEqual(
                WorkspaceService(session).get_for_user(self.user_b.user_id).version, 2
            )

    def test_withdrawn_skill_can_only_be_retained_or_removed_by_its_owner(self) -> None:
        owner = {'Authorization': f'Bearer {self.user_a.plaintext_token.get_secret_value()}'}
        other = {'Authorization': f'Bearer {self.user_b.plaintext_token.get_secret_value()}'}
        route = '/api/v1/workspace/skills'
        payload = {'expected_version': 2, 'skill_ids': ['skill-b', 'withdrawn-skill']}
        self.assertEqual(self.client.post(route, headers=other, json=payload).status_code, 400)
        self.assertEqual(
            self.client.get('/api/v1/skills/catalogue', headers=owner, params={'q': 'withdrawn'}).json()['items'],
            [],
        )
        retained = self.client.post(route, headers=owner, json=payload)
        self.assertEqual(retained.status_code, 200)
        self.assertEqual(retained.json()['withdrawn_skill_ids'], ['withdrawn-skill'])
        payload['expected_version'] = 3
        payload['skill_ids'] = ['skill-b']
        removed = self.client.post(route, headers=owner, json=payload)
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(removed.json()['withdrawn_skill_ids'], [])
        payload['skill_ids'].append('withdrawn-skill')
        self.assertEqual(self.client.post(route, headers=owner, json=payload).status_code, 409)
        payload['expected_version'] = 4
        self.assertEqual(self.client.post(route, headers=owner, json=payload).status_code, 400)

    def test_invalid_and_stale_selections_preserve_the_latest_assignment(self) -> None:
        headers = {
            'Authorization': f'Bearer {self.user_a.plaintext_token.get_secret_value()}'
        }
        route = '/api/v1/workspace/skills'
        for payload, status in (
            ({'expected_version': 2, 'skill_ids': ['skill-b', 'unknown-skill']}, 400),
            ({'expected_version': 2, 'skill_ids': ['skill-b', 'skill-b']}, 422),
            (
                {
                    'expected_version': 2,
                    'skill_ids': [],
                    'user_id': self.user_b.user_id,
                },
                422,
            ),
        ):
            with self.subTest(status=status):
                self.assertEqual(
                    self.client.post(route, headers=headers, json=payload).status_code,
                    status,
                )
        self.assertEqual(
            self.client.get('/api/v1/workspace', headers=headers).json()['version'], 2
        )
        with self.database.create_session() as session, session.begin():
            WorkspaceService(session).replace_skill_ids(
                self.user_a.user_id, 2, ('skill-b',), datetime.now(UTC)
            )
        stale = self.client.post(
            route, headers=headers, json={'expected_version': 2, 'skill_ids': []}
        )
        self.assertEqual(stale.status_code, 409)
        latest = self.client.get('/api/v1/workspace', headers=headers).json()
        self.assertEqual(latest['version'], 3)
        self.assertEqual([skill['skill_id'] for skill in latest['skills']], ['skill-b'])

    def test_catalogue_failure_is_not_reported_as_an_empty_workspace(self) -> None:
        with patch.object(
            UserWorkspaceApi,
            '_get_catalogue',
            side_effect=ValueError('Private synthetic diagnostic.'),
        ):
            response = self.client.get(
                '/api/v1/workspace',
                headers={
                    'Authorization': f'Bearer {self.user_a.plaintext_token.get_secret_value()}'
                },
            )
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertNotIn('Private synthetic diagnostic.', response.text)
        self.assertNotIn('skills', response.json())
