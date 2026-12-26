# TDR-0019: The repository fetches the counts of open feedback, Toon does not push

- Status: Accepted
- Date: 2026-12-24

## Context

Feedback waits in Toon, and nothing outside Toon said so. Most sites are
published from a GitHub repository, and that is where the team works on the
pull request the feedback is about.

Toon knows which repository a site is linked to and checks the ID token of
its workflows. It holds no credential for that repository. The repository can
be public while the site is not.

Rejected:

- A GitHub App of Toon that writes issues and comments. It would be faster,
  but Toon would hold a private key with write access to the repositories of
  many organisations, each of which has to approve the app.
- Toon triggering a workflow (`repository_dispatch`) when feedback comes in.
  That takes the same write access.
- The text of the feedback in the issue. In a public repository that
  publishes what a visitor wrote to the site team, and a copy outside Toon
  escapes the retention and a submitter's own delete.
- Starting a Claude session on new feedback by itself. Text from strangers
  would then steer an assistant that can change code, before anyone read it.

## Decision

GitHub is the main channel that says feedback is waiting. A workflow in the
repository asks Toon for the counts with its own ID token and writes the issue
with its own GitHub token, hourly unless the repository chooses otherwise. Toon
answers with numbers only. Reading and resolving stay in Toon. How it works is
in `docs/design.md` §16.11.

Other channels, such as e-mail or Mattermost, are options beside it that are
off until someone turns them on.

## Consequences

- No new secret on either side, and a site without the workflow changes
  nothing.
- The issue is up to an hour behind, or longer when GitHub starts a schedule
  late. GitHub turns the schedule off in a public repository after 60 days
  without activity.
- Every workflow of the linked repository, on any branch, can read the
  counts. It could already publish.
- A site without a repository on GitHub gets nothing from this.

## Revisit when

GitHub lets an outside service start a workflow without write access to the
repository, or an hour turns out to be too slow for the teams that use it.
