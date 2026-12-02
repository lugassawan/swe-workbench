# Tech Spec: <Title>

**Status:** <Draft | Ready to build | In progress | Done> · **Author:** <name> · **Date:** <YYYY-MM-DD> · **Design doc / RFC / ADR:** <link to the aligned design this spec implements>

## Overview

<!-- What is being built, in two or three sentences. This is a build plan, not a debate: the design is already agreed. -->

<summary of the build>

## Requirements

<!-- Functional and non-functional, each testable. -->

- **Functional:** <requirement>
- **Non-functional:** <requirement with a number, e.g. p95 under <N> ms>

## Architecture

<!-- Components, boundaries, and data flow as built. Link the design doc rather than re-arguing it. -->

<architecture description>

## Interfaces

<!-- APIs, events, schemas, and config: exact shapes, error cases, and versioning. -->

| Interface | Shape | Errors | Owner |
|---|---|---|---|
| <name> | <signature or schema> | <error cases> | <team> |

## Task breakdown

<!-- Independently shippable units in dependency order, each small enough to review in one sitting. -->

| # | Task | Depends on | Estimate | Owner |
|---|---|---|---|---|
| 1 | <task> | — | <size> | <name> |

## Testing

<!-- What proves it works: unit, integration, and end-to-end coverage, plus data and load needs. -->

- <test approach>

## Rollout

<!-- Flags, phasing, monitoring, and rollback for the build. -->

- **Flags:** <flag names and defaults>
- **Monitoring:** <metrics and alerts>
- **Rollback:** <how to undo>
