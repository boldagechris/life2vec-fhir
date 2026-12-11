# Security assumptions and deployment notes

Status: Phase 3. This covers the local prototype. The requirements for a future deployment inside Statistics Denmark's research environment will be completed in Phase 6.

## Scope and assumptions
* **Synthetic data only.** No real persons, CPR numbers, registry records or life2vec weights are ever processed. Every FHIR resource carries the `v3-ActReason#HTEST` label and a narrative stating that it is synthetic.
* **Single-user, local machine.** All services bind to `127.0.0.1`. There is **no authentication or authorisation** on HAPI or (later) the API. That is acceptable only under this assumption.
* FHIR conformance is **not** evidence of GDPR, EHDS or AI Act compliance, and no such claim is made.

## Local stack (docker-compose.yml)
| Control | State |
|---|---|
| Images | Pinned by digest: HAPI JPA starter v9.0.0-1, PostgreSQL 16.6-alpine, Temurin 21 (validator, healthcheck build) |
| Network exposure | HAPI is on `127.0.0.1:${L2VF_HAPI_PORT:-8090}` only. PostgreSQL is not published, and it sits on an `internal: true` network. |
| Credentials | `POSTGRES_PASSWORD` is in `.env` (git-ignored, mode 600, random 24-byte hex from `make setup`). `.env.example` holds placeholders only. |
| HAPI MCP endpoint | **Disabled.** The starter enables a Model Context Protocol endpoint for AI clients by default. |
| Telemetry | The image ships an OpenTelemetry Java agent, but it is not attached in the entrypoint. `OTEL_SDK_DISABLED=true` is set as a safeguard. Actuator exposes only `/actuator/health`. |
| HAPI process | Runs as non-root uid 65532 in a distroless image |
| FHIR packages | Loaded from local files verified against `infrastructure/packages/packages.lock` (SHA-256). The lock values for `hl7.terminology.r4` and `hl7.fhir.uv.extensions.r4` were recorded on first download (trust on first use). |
| HL7 validator | Jar SHA-256 is verified before every use. It runs with `-tx n/a`, so nothing is sent to terminology servers. |

## REST API and research interface (Phase 5)
* uvicorn binds to `127.0.0.1:8000`. CORS allows only the local Vite dev origins (`127.0.0.1:5173`, `localhost:5173`).
* There is **no authentication**. Anyone with local access can start training and inference jobs. Jobs run the project CLIs as subprocesses with fixed argument lists; request values are validated (pydantic) and never interpolated into a shell.
* The job database `var/app.db` (SQLite) holds application state only. Jobs interrupted by a restart are marked failed.

## Known weaknesses (accepted for local use, must be fixed before any non-local deployment)
* HAPI logs that **SSRF protection is disabled** in its validator: content being validated can make the server fetch arbitrary URLs. HAPI also logs that the **remote package allow-list allows all URLs**.
* There is no access control, audit log review, TLS, or rate limiting.
* The HL7 validator tries to fetch unknown canonical URLs (e.g. a mistyped profile) from hl7.org, and needs network access to download packages on first use.
* The test suite writes test lineages into the same local HAPI database as the demo. IDs are content-derived and dataset-scoped, so they do not collide, but this is not isolated.
* SHA-256 values detect modification. They are not signatures and do not prove authenticity.

## Before any non-local deployment (to be expanded in Phase 6)
Authentication and authorisation (e.g. SMART on FHIR / OAuth2), TLS, SSRF protection and an outbound allow-list, secret management outside `.env`, audit logging, signed manifests (for authenticity, not only integrity), backup and retention policies, and a DPIA. For Statistics Denmark there are additional institutional requirements: Research Scheme approvals, project-level access control, output control (micro-data never leaves the environment), and no external network access.
