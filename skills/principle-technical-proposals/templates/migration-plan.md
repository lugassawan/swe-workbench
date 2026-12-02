# Migration Plan: <Title>

**Status:** <Draft | Approved | In progress | Complete> · **Owner:** <name> · **Date:** <YYYY-MM-DD>

## Motivation

<!-- Why migrate now, and what happens if you do not. -->

<reason and deadline pressure>

## Current state

<!-- What exists today: systems, data volumes, callers, and known quirks. -->

<current architecture and scale>

## Target state

<!-- What done looks like, including what gets deleted at the end. -->

<target architecture and end-state checks>

## Phases

<!-- Each phase independently deployable and reversible. For schema changes, follow expand, migrate, contract. -->

| Phase | Change | Entry criteria | Exit criteria | Rollback |
|---|---|---|---|---|
| 1 | <expand: add new alongside old> | <criteria> | <criteria> | <how to undo> |
| 2 | <migrate: move data or callers> | <criteria> | <criteria> | <how to undo> |
| 3 | <contract: remove old> | <criteria> | <criteria> | <how to undo> |

## Rollback

<!-- The overall plan to return to the current state, the point of no return, and who can call it. -->

- **Trigger:** <condition that aborts the migration>
- **Point of no return:** <phase after which rollback is no longer possible>

## Verification

<!-- How you prove each phase worked: row counts, checksums, shadow reads, error rates. -->

- <check and threshold>

## Cutover

<!-- The switch itself: timing, freeze windows, communication, and on-call coverage. -->

- **Window:** <date and duration>
- **Owner on call:** <name>
