---
title: "One tool, two pins: keeping uv in sync between CI and the container image"
slug: uv-version-alignment
date: 2026-12-23
tags: [ci, uv, docker, dependabot, reproducibility]
summary: "Dependabot proposed uv 0.14.0 for Futverso's API image, but the CI workflow pins uv in a variable Dependabot does not read. Why both pins should move together, what we checked in the upgrade, and what is still manual."
status: draft
---

# One tool, two pins: keeping uv in sync between CI and the container image

## Context

Futverso's API uses [uv](https://docs.astral.sh/uv/) to install its locked Python
dependencies. The version is pinned in two places. The image build copies the binary from
the official image:

```dockerfile
FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv
```

The CI jobs that run on the host install it with `astral-sh/setup-uv`:

```yaml
env:
  UV_VERSION: "0.14.0"
```

## Problem

Dependabot opened [PR #6](https://github.com/sthefanoc/futverso/pull/6) to move the image
from 0.11.32 to 0.14.0. It reads `FROM` lines, but not an arbitrary workflow variable.
Merging that PR alone would leave CI testing with one uv and building the image with
another. Its checks were green: the `container` job built the image with the new uv, while
the lock check, tests and audit still ran on the old one.

## Alternatives considered

- **Leave CI on 0.11.32.** Works today, but the two versions keep drifting apart.
- **Read the version from the Dockerfile in CI.** Removes the second pin, at the cost of
  parsing a Dockerfile in every job. Possible later.
- **Bump the variable by hand and document it.** Chosen: one line, no new machinery.

## Implementation

`UV_VERSION` is now 0.14.0, with a comment pointing at the Dockerfile. The API README and
ADRs 011, 014 and 015 name the new version, and the technical debt table lists the manual
step. Records of past validation runs keep 0.11.32, because that is what those runs used.

## Tests

Run locally on 2026-12-23 with uv 0.14.0 and Python 3.13.18, on `staging` with PR #6 merged
in:

| Check | Result |
|---|---|
| `make lock-check` | Pass, `uv.lock` unchanged |
| `make lint-api`, `make openapi-check` | Pass |
| `make test-all` (PostgreSQL 16.16, Redis) | 149 passed, 97.29% coverage |
| The two `uv sync` commands from the Dockerfile, on the host | Pass |
| `make audit-api` | Not verified locally: the sandbox blocks `api.osv.dev` |

The full image build ran in PR #6's CI, not locally.

## Trade-offs

- The pins are still two. A future uv PR from Dependabot needs the same manual change.
- `uv audit` is still a preview command in 0.14, so its flags can change in a later upgrade.
- Dependabot could not apply the 7-day cooldown to the image, because the registry gave no
  publication date. uv 0.14.0 was published on 2026-12-17, so the wait has to be checked by
  hand.

## Next steps

Merge this change together with PR #6 once the cooldown has passed. If the manual step is
missed in a later upgrade, derive the version from the Dockerfile or add a check to CI.
