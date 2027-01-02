# TDR-0027: A release that fails its check is not rolled back

- Status: Accepted
- Date: 2027-01-02

## Context

A release was done once ZAD had finished its task. That task also succeeds
when the app was synced but does not run, and then carries only a warning, so
a release could be green with production down. Since #298 the job
`production` asks both hosts after the rollout (`docs/deploying-on-zad.md`
§8). When they do not answer as they should, something has to happen.

Alternatives:

- Roll back to the previous image automatically. The entrypoint runs
  `alembic upgrade head` under `set -eu`, so an older image does not start on
  a database with a migration it does not know. A rollback would then take
  down what might still run. It also does nothing for a cause outside the
  image: a full volume, a wrong base URL or an outage of the platform.
- Roll back automatically only without a new migration. That is a second
  route to production, used rarely, that has to work on the day it is needed.
- Only warn. Then a release with production down is green again.

## Decision

The job `production` fails and says what each host answered. A person decides:
fix the cause and run the job again, release a fix, or go back by hand. The
steps are in `docs/releasing.md` ("When production fails its check").

## Consequences

- Production stays as the rollout left it until someone acts.
- GitHub notifies who started a run, and the release App starts this one.
  Whoever merges a release has to look at the run.
- A full volume or a broken connection to the identity provider makes Toon
  report `degraded`, and a release then goes red although it runs.
- The check is written out in both `deploy.yml` and `preview.yml`. TDR-0016
  named this as the moment to let `beta` and the release share one rollout.
  They do not: the jobs of `preview.yml` check out no code, so they cannot
  use a shared script or action of this repository, and production keeps its
  settings on ZAD where a preview gets them from the workflow.
- BIO2 8.32.01 (version 1.3, Staatscourant 2026, 7416), mandatory for the
  government, asks for a described rollback plan with a change. Those steps
  are that plan. BIO2 8.31 and 8.32 ask for no check after a rollout.

## Revisit when

Every migration also runs under the previous image, or ZAD can put back the
previous image together with its database.
