from collections import Counter, defaultdict
from urllib.parse import urlsplit, urlunsplit

from ...models.capabilities.capability import Capability
from ...models.skills.skill_catalogue_snapshot import SkillCatalogueSnapshot
from .regex_examples import regex_examples


class CatalogueExplorer:
    def __init__(
        self, snapshot: SkillCatalogueSnapshot, skill_domains: dict[str, set[str]]
    ) -> None:
        """
        Index the public metadata for one immutable Git revision.

        :param snapshot Active validated Skill and Capability catalogue.
        :param skill_domains Skill IDs mapped to their catalogue domains.
        """
        self._revision = snapshot.commit_sha
        runtime = snapshot.capability_runtime_snapshot
        self._endpoints = defaultdict(list)
        if runtime is not None:
            aliases_by_target = {target.id: target.aliases for target in runtime.targets}
            for provider in sorted(runtime.providers, key=lambda item: item.provider_name):
                url = urlsplit(str(provider.base_url))
                routing = provider.routing
                target_ids = (
                    [routing.target_id] if routing.target_id is not None
                    else sorted(binding.target_id for binding in routing.target_bindings)
                )
                endpoint = {
                    'name': provider.provider_name,
                    'url': urlunsplit((url.scheme, url.netloc.rsplit('@', 1)[-1], url.path, '', '')),
                    'routing_mode': routing.mode,
                    'target_aliases': list(dict.fromkeys(
                        alias for target_id in target_ids for alias in aliases_by_target[target_id]
                    )),
                    'target_argument_name': routing.target_argument_name,
                }
                for tool_name in provider.allowed_tool_names:
                    self._endpoints[provider.provider_type, tool_name].append(endpoint)
        self._capability_definitions = {
            capability.name: capability
            for capability in sorted(runtime.capabilities, key=lambda item: item.name)
        } if runtime is not None else {}
        self._capabilities = {
            capability.name: {
                'id': capability.name,
                'domains': (capability.name.split('.', 1)[0],),
                'description': capability.description,
                'inputs': sorted({
                    name
                    for provider in capability.provider_bindings
                    for argument in provider.argument_bindings
                    for name in argument.semantic_argument_names
                }),
            }
            for capability in self._capability_definitions.values()
        }
        self._skills = {}
        self._declared = {}
        self._referenced_by = defaultdict(list)
        for skill in sorted(snapshot.skills, key=lambda item: item.name):
            self._skills[skill.name] = {
                'id': skill.name,
                'domains': sorted(skill_domains[skill.name]),
                'description': skill.description,
            }
            references = [
                {'id': name, 'required': required, 'defined': name in self._capabilities}
                for required, names in (
                    (True, skill.required_capability_names),
                    (False, skill.optional_capability_names),
                )
                for name in sorted(names)
            ]
            self._declared[skill.name] = references
            for reference in references:
                self._referenced_by[reference['id']].append({
                    'id': skill.name,
                    'required': reference['required'],
                    'defined': True,
                })

    def browse(
        self,
        mode: str,
        domain: str | None,
        query: str,
        unreferenced: bool,
        selected: str | None,
        offset: int,
        reference_domain: str | None,
        reference_offset: int,
        limit: int,
    ) -> dict:
        """
        Return one inventory page and the paged relationships of its selected entry.

        :param mode Capabilities or Skills browsing direction.
        :param domain Optional domain filter for the inventory.
        :param query Search terms applied to IDs, descriptions and domains.
        :param unreferenced Whether to restrict capabilities to zero references.
        :param selected Optional entry to select and bring into view.
        :param offset Starting position in the inventory.
        :param reference_domain Optional domain of referring Skills.
        :param reference_offset Starting position in the reference list.
        :param limit Maximum size of either page.

        :return Catalogue revision, domain counts, inventory and selected detail.
        """
        capabilities = mode == 'capabilities'
        inventory = self._capabilities if capabilities else self._skills
        links = self._referenced_by if capabilities else self._declared
        terms = query.casefold().replace('-', ' ').replace('.', ' ').split()
        matches = []
        counts = Counter()
        total = 0
        for key, item in inventory.items():
            if capabilities and unreferenced and links.get(key):
                continue
            text = ' '.join((key, item['description'], *item['domains']))
            text = text.casefold().replace('-', ' ').replace('.', ' ')
            if not all(term in text for term in terms):
                continue
            total += 1
            counts.update(item['domains'])
            if domain is None or domain in item['domains']:
                matches.append(key)

        if selected in matches:
            offset = matches.index(selected) // limit * limit
        else:
            offset = min(offset, max(0, (len(matches) - 1) // limit * limit))
        page = matches[offset : offset + limit]
        selected = selected if selected in page else next(iter(page), None)
        detail = None
        if selected is not None:
            detail = {
                **inventory[selected],
                **self._reference_page(
                    links.get(selected, []), capabilities, reference_domain,
                    reference_offset, limit,
                ),
            }
            if capabilities:
                detail['bindings'] = self._describe_bindings(
                    self._capability_definitions[selected]
                )
        return {
            'revision': self._revision,
            'domains': dict(sorted(counts.items())),
            'total': total,
            'inventory': {
                'items': [
                    {**inventory[key], 'reference_count': len(links.get(key, []))}
                    for key in page
                ],
                'total': len(matches),
                'offset': offset,
                'limit': limit,
            },
            'selected': detail,
        }

    def _describe_bindings(self, capability: Capability) -> list[dict]:
        """
        Project the selected capability's mapping and result-processing metadata.

        Include configured values, templates and validation patterns.

        :param capability Validated definition from the active Git revision.

        :return Displayable provider bindings in configured priority order.
        """
        bindings = []
        for binding in sorted(capability.provider_bindings, key=lambda item: item.priority):
            result = binding.result_binding
            bindings.append({
                'provider_type': binding.provider_type,
                'tool_name': binding.tool_name,
                'priority': binding.priority,
                'read_only': binding.read_only,
                'endpoints': self._endpoints.get((binding.provider_type, binding.tool_name), ()),
                'arguments': [
                    {
                        'tool_argument_name': argument.tool_argument_name,
                        'source': argument.source,
                        'semantic_argument_names': argument.semantic_argument_names,
                        'required': argument.required,
                        'validated_inputs': sorted(argument.semantic_argument_patterns),
                        'semantic_argument_patterns': argument.semantic_argument_patterns,
                        'pattern_examples': {
                            name: regex_examples(pattern)
                            for name, pattern in argument.semantic_argument_patterns.items()
                        },
                        'value_template': argument.value_template,
                        **(
                            {'fixed_value': argument.fixed_value}
                            if argument.source == 'fixed' else {}
                        ),
                    }
                    for argument in binding.argument_bindings
                ],
                'result': None if result is None else {
                    'content_source': result.content_source,
                    'content_media_type': result.content_media_type,
                    'content_block_index': result.content_block_index,
                    'json_pointer': result.json_pointer,
                    'operation': result.operation,
                    'output_field': result.output_field,
                    'evidence_tool_argument_names': result.evidence_tool_argument_names,
                    'maximum_response_characters': result.maximum_response_characters,
                    'maximum_collection_items': result.maximum_collection_items,
                },
            })
        return bindings

    def _reference_page(
        self,
        references: list[dict],
        capabilities: bool,
        domain: str | None,
        offset: int,
        limit: int,
    ) -> dict:
        """
        Group referencing Skills by domain and return only one page of references.

        :param references All declarations associated with the selected item.
        :param capabilities Whether references point to Skills.
        :param domain Optional referring Skill domain to show.
        :param offset Starting position in the reference list.
        :param limit Maximum number of references on the page.

        :return Reference counts, domain counts and the requested page.
        """
        domains = Counter()
        visible = references
        if capabilities:
            for reference in references:
                domains.update(self._skills[reference['id']]['domains'])
            if domain is not None:
                visible = [
                    reference for reference in references
                    if domain in self._skills[reference['id']]['domains']
                ]
        offset = min(offset, max(0, (len(visible) - 1) // limit * limit))
        return {
            'reference_count': len(references),
            'reference_domains': dict(sorted(domains.items())),
            'references': {
                'items': [
                    {**reference, 'domains': self._skills[reference['id']]['domains']}
                    if capabilities else reference
                    for reference in visible[offset : offset + limit]
                ],
                'total': len(visible),
                'offset': offset,
                'limit': limit,
            },
        }
