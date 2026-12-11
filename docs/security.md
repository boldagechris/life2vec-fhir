# Security assumptions and deployment notes

Status: Phase 6. Sections 1–4 cover the local prototype. The last section lists requirements for a possible future deployment inside Statistics Denmark's research environment. No such deployment exists or is planned.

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

## Before any non-local deployment
These are needed in any setting beyond one person's machine:
* authentication and authorisation (e.g. SMART on FHIR / OAuth2), on HAPI and on the API;
* TLS;
* HAPI's SSRF protection, and an outbound allow-list (or no outbound network at all);
* secrets managed outside `.env`;
* audit logging, and a process for reviewing the logs;
* signed manifests: SHA-256 gives integrity, not authenticity;
* backup and retention policies;
* a DPIA;
* separate HAPI databases for tests and for real records.

## Requirements for a deployment inside Statistics Denmark's research environment
This is a requirements analysis for a hypothetical deployment. It is **not** a compliance assessment. Nothing in this project establishes compliance with GDPR, the Danish Data Protection Act, EHDS or the AI Act. FHIR conformance is not evidence of any of them.

The DST rules below are summarised from Statistics Denmark's public pages (retrieved 2026-12-11; sources at the end). Some are older documents, so **the current rules must be confirmed with DST Research Services before any design decision.**

### Institutional and legal
| Requirement | Source / status | Consequence for this prototype |
|---|---|---|
| Access to micro-data only through an **authorised Danish research environment**, approved by DST. Foreign researchers only through affiliation with such an environment. | DST microdata rules | The project needs an authorised institution and a DST project before any real data. The project owner must arrange this; it cannot be automated. |
| Work only at the authorised institution or an approved home workplace | DST microdata rules | No cloud, laptop or CI execution on real data |
| Breaches of the rules lead to sanctions. Older documents describe closing access for **all** projects of the institution for at least one month. | DST sanction rules (older documents; confirm) | Output control has to be part of the workflow, not left to individuals |
| A legal basis for processing, and an approved project scope | GDPR / Danish law. Not assessed here. | The legal basis cannot be coded in FHIR with the pinned terminology (G-28). It has to live in project documents that the Contract placeholder (`evaluation/governance.py`) can only point to. |
| The original life2vec weights are available only through DST's research scheme | life2vec README (Phase 0) | They are never retrieved by this project. Any use belongs inside the DST environment under its own approval. |

### Technical
| Requirement | Consequence for this prototype |
|---|---|
| **Micro-data never leaves DST's research machines, in any form.** DST counts logs listing pseudonymised person numbers as micro-data too. | Per-person outputs stay inside: the embeddings, per-person risk scores and the hypothesis engine's working data. The FHIR export of this prototype is group-level by design (AD-7, AD-31), but its manifests and attachments must be screened too: file names, row counts and parameters are fine, person-level values are not. |
| **Output control.** Results may be transferred out only after disclosure control. DST publishes a minimum of **3 observations per table cell** (one older university summary cites 5 raw values, so confirm the current rule). DST logs all transferred output, samples it, and scans risk-marked files, files over 1 MB and files that cannot be scanned. The user remains responsible. | Every FHIR Observation component that is a count, and every statistic derived from small counts, needs a disclosure check before export. `evaluation/governance.output_control_screen` is a **screen** of count components only (demo: 0 of 33 below 3). It is not DST's disclosure control and does not cover derived statistics (RR, CI, AUC on small groups) or extreme values. DST has separate rules for minima, maxima and percentiles. |
| **No external network access** from the research environment (assumed; confirm with DST) | The HL7 validator must run fully offline: packages pre-loaded, `-tx n/a` (already so), and no fetching of unknown canonicals (it currently tries, see above). Docker images, the validator jar and the FHIR packages have to be imported through DST's software-installation process, if allowed at all. |
| Software runs in DST's environment, not in this project's Docker stack (assumed; confirm) | HAPI and PostgreSQL may not be available. The FHIR layer would then have to produce files (bundles) for validation, with no server, or use a server DST provides. |
| Project-level access control | Map project membership to the `RESCOMPT` label (research project compartment) and enforce it on the server. Labels alone enforce nothing (G-22, G-23). |
| Audit trail of who ran what | Execution manifests record runs but not the person (`human_involvement` is free text). A deployment needs authenticated user identity in the manifests and Provenance agents, plus signed manifests. |

### What would and would not change in the design
* **Unchanged:**
  * immutable manifests and the SHA-256 identity of data and checkpoints;
  * the AIAST labelling and the AI-Provenance chain;
  * layered validation (L1 / L2).
* **Changed:**
  * the input layer (DST registers instead of the synthetic generator, with DST's own pseudonymised identifiers);
  * the location of every per-person artefact (inside only);
  * an output-control step placed **before** `export`, so that anything leaving the environment has already passed DST's disclosure control;
  * security labels with real confidentiality (`R`) instead of `HTEST`.
* **Not covered by the prototype at all:**
  * DST's actual approval process and data agreements;
  * DPIA and legal assessment;
  * the people and procedures for disclosure review.

### Sources (Statistics Denmark, retrieved 2026-12-11)
* Rules for working with microdata: https://www.dst.dk/en/TilSalg/data-til-forskning/regler-og-datasikkerhed/regler-for-arbejdet-med-mikrodata
* Rules on transfer of analysis results: https://www.dst.dk/en/TilSalg/data-til-forskning/regler-og-datasikkerhed/regler-for-hjemtagelse-af-analyseresultater
* Regler for hjemtagelse af analyseresultater: https://www.dst.dk/da/TilSalg/Forskningsservice/hjemtagelse-af-analyseresultater
* Sanktionsregler: https://www.dst.dk/da/TilSalg/data-til-forskning/regler-og-datasikkerhed/sanktionsregler
* The Danish system for access to micro data (April 2014): https://www.dst.dk/Site/Dst/SingleFiles/GetArchiveFile.aspx?fi=645846915&fo=0&ext=forskning
* Data Confidentiality Policy (19 December 2024): https://www.dst.dk/Site/Dst/SingleFiles/GetArchiveFile.aspx?fi=502998790&fo=0&ext=formid
