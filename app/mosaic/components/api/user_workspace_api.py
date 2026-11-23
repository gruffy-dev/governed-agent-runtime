from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Response

from ...models.identity.trusted_request_context import TrustedRequestContext
from ...models.skills.skill_catalogue_snapshot import SkillCatalogueSnapshot
from ...models.workspace.user_workspace_summary import UserWorkspaceSummary
from ...models.workspace.workspace_skill_selection import WorkspaceSkillSelection
from ...models.workspace.workspace_skill_summary import WorkspaceSkillSummary
from ...models.workspace_skill_set import WorkspaceSkillSet
from ..identity import trusted_request_context_dependency
from ..persistence.mosaic_database import MosaicDatabase
from ..persistence.stale_workspace_version_error import StaleWorkspaceVersionError
from ..persistence.workspace_service import WorkspaceService
from .catalogue_explorer import CatalogueExplorer


class UserWorkspaceApi:
    def __init__(
        self,
        database: MosaicDatabase,
        context_dependency: trusted_request_context_dependency.TrustedRequestContextDependency,
        catalogue_snapshot: SkillCatalogueSnapshot | None = None,
    ) -> None:
        """
        Bind browser workspace management to trusted ownership.

        :param database: Backend-owned identity and workspace database.
        :param context_dependency: Backend-owned authenticated identity dependency.
        :param catalogue_snapshot: Optional immutable catalogue supplied at composition.
        """
        self._database = database
        self._context_dependency = context_dependency
        self._catalogue_snapshot = catalogue_snapshot
        self._explorer: CatalogueExplorer | None = None

    def register_routes(self, application: FastAPI) -> None:
        """
        Register the signed-in user's workspace without caller identity selectors.

        :param application: Public MOSAIC application receiving the workspace routes.
        """
        router = APIRouter(prefix='/api/v1')

        def get_workspace(
            response: Response,
            context: Annotated[
                TrustedRequestContext, Depends(self._context_dependency)
            ],
        ) -> UserWorkspaceSummary:
            """
            Return current assigned Skill metadata for the authenticated owner.

            Assignment edits apply to subsequent Goals. This response must not be
            interpreted as changing the immutable snapshot of an active Goal.

            :param response: Response receiving a private-data caching prohibition.
            :param context: Server-derived user and application identity.

            :return: Read-only owner and assigned Skill metadata, never credentials.
            """
            response.headers['Cache-Control'] = 'no-store'
            return self._get_workspace(context)

        router.add_api_route(
            '/workspace',
            get_workspace,
            methods=['GET'],
            response_model=UserWorkspaceSummary,
        )

        @router.get('/skills')
        def list_skills(
            response: Response,
            context: Annotated[
                TrustedRequestContext, Depends(self._context_dependency)
            ],
        ) -> tuple[WorkspaceSkillSummary, ...]:
            """
            List display metadata for published Skills available to signed-in users.

            :param response: Response receiving a private-data caching prohibition.
            :param context: Required trusted authentication context.

            :return: Published Skill display metadata.
            """
            response.headers['Cache-Control'] = 'no-store'
            return self._summarise_skills(self._get_catalogue())

        @router.get('/skills/catalogue')
        def browse_skills(
            response: Response,
            context: Annotated[
                TrustedRequestContext, Depends(self._context_dependency)
            ],
            domain: Annotated[str | None, Query(min_length=1, max_length=129)] = None,
            function: Annotated[str | None, Query(min_length=1, max_length=129)] = None,
            q: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
            offset: Annotated[int, Query(ge=0)] = 0,
            limit: Annotated[int, Query(ge=1, le=100)] = 30,
        ) -> dict[str, tuple[str | WorkspaceSkillSummary, ...] | int | None]:
            """
            Page through published domains, functions, Skills or search results.

            :param response: Response receiving a private-data caching prohibition.
            :param context: Required trusted authentication context.
            :param domain: Domain whose functions or Skills to list.
            :param function: Function whose Skills to list within the domain.
            :param q: Case-insensitive search across names, descriptions and groups.
            :param offset: Starting position within the sorted results.
            :param limit: Maximum results to return.

            :return: Page items and the next offset, when more results exist.

            :raise HTTPException: If browsing and search parameters are combined.
            """
            response.headers['Cache-Control'] = 'no-store'
            if (function is not None and domain is None) or (
                q is not None and domain is not None
            ):
                raise HTTPException(400, 'Invalid catalogue filters')
            snapshot = self._get_catalogue()
            paths = self._catalogue_paths(snapshot)
            if q is not None:
                terms = q.replace('-', ' ').replace('/', ' ').casefold().split()
                matches = []
                for skill in snapshot.skills:
                    text = ' '.join(
                        (skill.name, skill.description, *paths[skill.name])
                    ).replace('-', ' ').replace('/', ' ').casefold()
                    if terms and all(term in text for term in terms):
                        matches.append(skill.name)
                matches.sort()
            elif domain is None:
                matches = sorted(
                    {path.split('/')[0] for groups in paths.values() for path in groups}
                )
            elif function is None:
                prefix = f'{domain}/'
                matches = sorted({
                    path.removeprefix(prefix)
                    for groups in paths.values()
                    for path in groups
                    if path.startswith(prefix)
                })
            else:
                matches = sorted(
                    skill_id
                    for skill_id, groups in paths.items()
                    if f'{domain}/{function}' in groups
                )
            page = matches[offset : offset + limit]
            return {
                'items': self._summarise_skills(snapshot, set(page))
                if q is not None or function is not None
                else tuple(page),
                'next_offset': offset + limit
                if offset + limit < len(matches)
                else None,
            }

        @router.get('/catalogue')
        def browse_catalogue(
            response: Response,
            context: Annotated[
                TrustedRequestContext, Depends(self._context_dependency)
            ],
            mode: Literal['capabilities', 'skills'] = 'capabilities',
            domain: Annotated[str | None, Query(min_length=1, max_length=129)] = None,
            q: Annotated[str, Query(max_length=200)] = '',
            unreferenced: bool = False,
            selected: Annotated[str | None, Query(min_length=1, max_length=512)] = None,
            offset: Annotated[int, Query(ge=0)] = 0,
            reference_domain: Annotated[str | None, Query(min_length=1, max_length=129)] = None,
            reference_offset: Annotated[int, Query(ge=0)] = 0,
            limit: Annotated[int, Query(ge=1, le=100)] = 18,
        ) -> dict:
            """
            Browse public Skill and Capability metadata from the active revision.

            :param response Response receiving the caching policy.
            :param context Trusted authentication context.
            :param mode Catalogue browsing direction.
            :param domain Optional inventory domain.
            :param q Search text.
            :param unreferenced Whether to show only capabilities with no references.
            :param selected Item to focus.
            :param offset Inventory page offset.
            :param reference_domain Optional referencing Skill domain.
            :param reference_offset Reference page offset.
            :param limit Maximum rows in each page.

            :return Paged display metadata and the active revision.
            """
            response.headers['Cache-Control'] = 'no-store'
            if self._explorer is None:
                snapshot = self._get_catalogue()
                domains = {
                    key: {path.split('/', 1)[0] for path in paths}
                    for key, paths in self._catalogue_paths(snapshot).items()
                }
                self._explorer = CatalogueExplorer(snapshot, domains)
            return self._explorer.browse(
                mode, domain, q, unreferenced, selected, offset,
                reference_domain, reference_offset, limit,
            )

        @router.post('/workspace/skills')
        def save_skills(
            selection: WorkspaceSkillSelection,
            response: Response,
            context: Annotated[
                TrustedRequestContext, Depends(self._context_dependency)
            ],
        ) -> UserWorkspaceSummary:
            """
            Save a complete Skill selection for the authenticated user's workspace.

            :param selection: Selected IDs and the version read before editing.
            :param response: Response receiving a private-data caching prohibition.
            :param context: Trusted workspace owner identity.

            :return: Saved workspace selection and its new version.

            :raises HTTPException: If the selection is unavailable or the version is stale.
            """
            response.headers['Cache-Control'] = 'no-store'
            snapshot = self._get_catalogue() if selection.skill_ids else None
            headers = {'Cache-Control': 'no-store'}
            withdrawn = set(selection.skill_ids) - (
                {skill.name for skill in snapshot.skills} if snapshot is not None else set()
            )
            try:
                with self._database.create_session() as session, session.begin():
                    service = WorkspaceService(session)
                    if withdrawn:
                        current = service.get_for_user(context.user_id)
                        if current is None:
                            raise ValueError('Workspace does not exist.')
                        if current.version != selection.expected_version:
                            raise StaleWorkspaceVersionError('Workspace version is stale.')
                        if not withdrawn.issubset(current.skill_ids):
                            raise HTTPException(400, 'Invalid Skill selection', headers=headers)
                    workspace = service.replace_skill_ids(
                        context.user_id,
                        selection.expected_version,
                        selection.skill_ids,
                        datetime.now(UTC),
                    )
            except StaleWorkspaceVersionError as error:
                raise HTTPException(
                    409, 'Workspace selection changed', headers=headers
                ) from error
            except ValueError as error:
                raise HTTPException(
                    404, 'Workspace not found', headers=headers
                ) from error
            return self._summarise_workspace(context.user_id, workspace, snapshot)

        application.include_router(router)

    def _get_workspace(self, context: TrustedRequestContext) -> UserWorkspaceSummary:
        """
        Project owned assignments and identify references absent from the catalogue.

        Missing or empty workspaces produce an empty list without importing the
        agent. Withdrawn references are reported separately from usable Skills.
        Instructions, schemas, capability declarations and provider data stay private.

        :param context: Validated owner; request parameters cannot override it.

        :return: Current workspace summary suitable for the read-only GUI panel.

        :raises Exception: If storage or catalogue loading fails; the public failure
            handler sanitises the error without returning internal exception text.
        """
        with self._database.create_session() as session:
            workspace = WorkspaceService(session).get_for_user(context.user_id)
        snapshot = (
            self._get_catalogue()
            if workspace is not None and workspace.skill_ids
            else None
        )
        return self._summarise_workspace(context.user_id, workspace, snapshot)

    def _summarise_workspace(
        self,
        user_id: str,
        workspace: WorkspaceSkillSet | None,
        snapshot: SkillCatalogueSnapshot | None,
    ) -> UserWorkspaceSummary:
        """
        Present a workspace using display metadata for its published Skills.

        :param user_id: Authenticated workspace owner.
        :param workspace: Current or newly saved workspace.
        :param snapshot: Published catalogue, when the workspace has selections.

        :return: Safe workspace summary.
        """
        selected = set(workspace.skill_ids) if workspace is not None else set()
        skills = self._summarise_skills(snapshot, selected) if snapshot is not None else ()
        return UserWorkspaceSummary(
            user_id=user_id,
            workspace_id=None if workspace is None else UUID(workspace.workspace_id),
            version=None if workspace is None else workspace.version,
            skills=skills,
            withdrawn_skill_ids=tuple(sorted(selected - {skill.skill_id for skill in skills})),
        )

    def _summarise_skills(
        self,
        snapshot: SkillCatalogueSnapshot,
        selected: set[str] | None = None,
    ) -> tuple[WorkspaceSkillSummary, ...]:
        """
        Build the display projection shared by the catalogue and workspace routes.

        :param snapshot: Published Skill catalogue.
        :param selected: Optional filter for the workspace's selected IDs.

        :return: Sorted display metadata without executable Skill content.
        """
        memberships: dict[str, list[str]] = {}
        for group in sorted(snapshot.groups, key=lambda item: item.group_id):
            for skill_id in group.skill_ids:
                if selected is None or skill_id in selected:
                    memberships.setdefault(skill_id, []).append(group.group_id)
        return tuple(
            WorkspaceSkillSummary(
                skill_id=skill.name,
                display_name=skill.name.replace('-', ' ').capitalize(),
                description=skill.description,
                kind=skill.kind,
                groups=tuple(memberships.get(skill.name, ())),
            )
            for skill in sorted(snapshot.skills, key=lambda item: item.name)
            if selected is None or skill.name in selected
        )

    def _catalogue_paths(self, snapshot: SkillCatalogueSnapshot) -> dict[str, set[str]]:
        """
        Place Skills at their most specific path within each domain.

        Use the reserved marker ~ for General functions and Ungrouped Skills.

        :param snapshot: Published Skill catalogue.

        :return: Browsable paths indexed by Skill ID.
        """
        memberships: dict[str, set[str]] = {
            skill.name: set() for skill in snapshot.skills
        }
        for group in snapshot.groups:
            for skill_id in group.skill_ids:
                memberships[skill_id].add(group.group_id)
        paths = {}
        for skill_id, groups in memberships.items():
            nested = {group for group in groups if '/' in group}
            parents = {group.split('/')[0] for group in nested}
            paths[skill_id] = nested | {
                f'{group}/~' for group in groups - nested - parents
            } or {'~/~'}
        return paths

    def _get_catalogue(self) -> SkillCatalogueSnapshot:
        """
        Reuse the normal agent's immutable catalogue without another synchronisation.

        Keep the import lazy so empty workspaces and isolated backend tests do not
        require ADA or model configuration merely to inspect signed-in identity.

        :return: Explicitly supplied or normal agent catalogue snapshot.

        :raises Exception: If the normal agent cannot initialise its catalogue.
        """
        if self._catalogue_snapshot is not None:
            return self._catalogue_snapshot
        from ...agent import skill_catalogue_snapshot

        return skill_catalogue_snapshot
