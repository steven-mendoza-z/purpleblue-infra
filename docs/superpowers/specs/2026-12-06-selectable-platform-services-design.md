# Selectable Purpleblue services per platform

**Date:** 2026-12-06  
**Status:** Selection and route validation implemented; platform deployment orchestration pending

## Goal

Create a `purpleblue-services` repository that owns the composition contract for three deployment modes:

1. A shared Purpleblue environment updated from changes merged to `main`.
2. An isolated platform environment installed by a reusable workflow, with an explicit selection such as IAM only, ERP only, IAM + ERP, or all available services.
3. A platform environment with one Gateway shared by selected Purpleblue services and platform-owned business applications.

Each platform has its own Gateway, Compose project, private backend network, data volumes, secrets, and service configuration. Nginx remains shared per server and directs public domains to each Gateway.

## Service selection

The central deployment selection lives at `environments/central/services.yml` and its Gateway route list at `environments/central/routes.yml`. Each platform owns its service and Gateway route manifests in its own repository. The consumer workflow reads those manifests and invokes actions only for selected services. This repository does not store consumer-specific manifests. IAM is exposed as a composite action so the caller can put the action step inside its own job-level GitHub Environment and provide that platform's scoped secrets; a reusable workflow job cannot attach the caller's Environment.

The versioned service-selection manifest identifies platform and environment, Gateway project ID, and a list of Purpleblue service IDs. The IDs must come from `services/catalog.yml`. A separate optional `platform_services` list allows the caller to declare only a business-app DNS alias and port for each app it deploys itself. The paired Gateway route file declares public host/path/method rules in the Gateway's route-manifest format. Validation requires each route to match either the upstream definition of a selected Purpleblue service or an explicitly declared platform service (including port and backend network). Arbitrary routes to undeclared upstreams are rejected. The Gateway receives only its routes file; the selection manifest stays with the caller.

For the shared-Gateway topology, the caller's deployment workflow connects both Purpleblue services and platform-owned business containers to the same private external Docker backend network in that platform environment. The DNS alias and port in `platform_services` must match the app's network attachment and listening port. Business-app code, Compose files, secrets, and release lifecycle remain owned by the platform repository.

The catalog declares each service's source repository, deployment artifact, upstream DNS alias and port, availability status, dependencies, and data isolation. Validation rejects unknown/unavailable services and missing required dependencies. ERP remains planned until a reproducible deployment artifact exists; it must not be silently treated as deployable.

Service and Gateway revisions are immutable release tags or commit SHAs. Per-platform deployment inputs and secrets are supplied by the caller's GitHub Environment, not committed in manifests.

## IAM and Gateway boundary

IAM does not run its own Gateway or register itself directly with Nginx. Its production Compose service publishes no host port and has no `VIRTUAL_HOST`; it joins only its internal database/egress networks and the platform's private backend network. The backend network gives the service a stable `iam` DNS alias.

Gateway supports IAM API routes through `iam:8000` on the backend network and JWKS through `http://iam:8000/.well-known/jwks.json`. The JWT issuer and public callbacks remain HTTPS. The existing remote IAM mode via HTTPS remains available for platforms using shared IAM.

Gateway strips client-supplied forwarding headers and sets trusted `X-Forwarded-Proto: https` for upstream applications, because Nginx has already redirected public HTTP traffic and terminates TLS.

## Workflow responsibilities

- Central deployment: triggered after merge to `main`, uses the central service selection and does not alter platform copies.
- Platform deployment: the consumer workflow owns manifest validation/orchestration. The IAM composite action accepts an immutable source revision, target/install identity, runtime configuration, and caller-scoped secrets; it creates/reuses an isolated backend network and Compose project and deploys IAM. Gateway remains a separate reusable workflow. For topology 3, that same caller workflow also connects its local business apps to the platform backend network and deploys them using its own process.
- Both flows validate the manifest and dependencies before host mutation, use narrowly scoped credentials, preserve unrelated Docker resources, and report health failures without deleting persistent data.

## Current scaffold and limits

The central deploy workflow and the reusable IAM composite action are implemented. The consumer repository still owns the workflow that reads its own selection manifest and chooses which deployment actions to call. The central workflow validates the central selection and deploys IAM followed by Gateway. IAM deployment now creates its isolated internal backend network when needed and requires a backup environment per instance. ERP has no deployable application artifact in this checkout.

Before production automation, define the image registry/version contract, the source refs for each service, per-platform secret mapping, central target settings, and rollback policy. Do not deploy the new private-only IAM Compose configuration until the corresponding Gateway and backend network exist for that environment.
