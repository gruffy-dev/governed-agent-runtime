# MOSAIC backend release notes

## Unreleased

## v0.7.0 · Capability Catalogue API

- Added an authenticated, paginated Catalogue API for the active Git revision.
  Supports domain browsing, search and capability lookups by exact ID.
- Added tool bindings, fixed values, templates, input validation, result
  extraction and limits to capability details.
- Added MCP server addresses, routing modes and user-facing aliases for
  each binding. Shared endpoints include the selector argument. The endpoint
  projection strips URL credentials, query strings and fragments.
- Added generation of up to three readable examples per regex, validated against
  the configured pattern and cached by exact regex text. Unsupported
  patterns retain their regex metadata and return an empty example list.
- Removed the Catalogue tests' dependency on the legacy example manifest and
  expanded coverage for navigation, metadata projection and regex examples.

## v0.6.0 · Background conversation jobs

- Added durable conversation jobs with status, stream replay and an explicit
  Stop action. Conversation details expose the latest job ID and status so
  clients can reconnect to in-flight work.
- Added idempotent message submissions and recovery of abandoned jobs.
  Stopping a job reconciles the conversation state so another turn can start.
  Updated the public API contract and regression tests for these flows.
- Added database maintenance at startup and hourly. Finished-job replay
  expires after one hour, and finished job records are retained for seven days.
- Replaced platform-specific SQLite job locking with the portable
  `portalocker` dependency. Backend environments include it via
  `app/requirements-backend.txt`.

## v0.5.0 · Git-backed runtime configuration and Mermaid support

- Added loading and validation of the capability runtime manifest from the configured Git
  revision before activation. Retain an existing valid cached release if a
  candidate revision fails validation.
- Standardised the snapshot loader and made runtime package tests use
  self-contained fixtures. Removed the superseded Splunk-specific test fixture.
- Added Mermaid formatting instructions to the agent. Diagram responses use
  complete code blocks labelled `mermaid`, with a diagram declaration and
  directions where required. Explanations sit outside the block, and
  required structured-output schemas take precedence.

**Upgrade note.** The configured Git revision must contain
`config/capability-runtime-snapshot.json`. The standalone file loader accepts
an explicit path for callers that use it.

## v0.4.0 · Self-service workspace APIs

- Added authenticated APIs so users can browse the catalogue by domain and
  function, search it and save their own workspace selections.
- Added versioned saves. A stale update returns `409 Conflict`. Saved
  selections apply to the next goal.
- Added withdrawn catalogue entries to the owner's workspace response so
  they can be removed.

## v0.3.0 · Integrations, TLS and live execution updates

- Consolidated capability bindings in the pilot runtime manifest, including
  read-only Splunk integrations.
- Added a clarification step when a target or required capability input is
  missing. The goal resumes once the user supplies it. Model-generated tool
  calls preserve Gemini thought signatures.
- Applied the shared outbound CA bundle to Git catalogue TLS verification.
- Added redacted ADK tool activity to the public stream so clients can
  report live progress during model execution.
- Standardised British spelling across code and tests and aligned callers with
  the catalogue synchronisation timeout configuration.

## v0.2.0 · Conversation APIs and live replies

- Added the public conversation contract and authenticated create, list and
  detail endpoints. Isolated the private Ada application and enforced trusted
  identity through session access, conversation ownership and execution.
  Added safe correlation references to API error responses.
- Added live model replies over authenticated ADK-format
  server-sent events. At this milestone, interrupting a stream marked
  the conversation unavailable for reuse.
- Added a read-only workspace API and configured browser-origin checks and
  CORS. Added opt-in smoke tests for private Ada session operations and
  streaming.
- Updated the pilot roadmap for backend network access and MCP hosting.

## v0.1.0 · Runtime and pilot access foundation

- Established the public baseline with goal orchestration, target-aware MCP
  execution, structured output validation and automated tests.
- Added a standalone backend, external runtime configuration and readiness
  checks. Added a separate `mosaic.db` beside session storage, with a SQLite
  engine, session factory and Alembic migrations applied before startup.
- Added user, access-token and workspace persistence, including enabled-state
  checks and versioned workspace assignments. Added protected pilot
  administration routes and the `mosaic-admin` CLI.
- Added bearer authentication, browser sign-in, trusted request identity and
  standard authentication failures. Updated FastAPI lifecycle handling,
  database disposal in tests and docstrings.
