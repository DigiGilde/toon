# TDR-0019: A CLI session ends twelve hours after login

- Status: Accepted
- Date: 2026-12-26

## Context

`toon login` gives the CLI a session that acts with all roles of its member:
it publishes, creates sites and links repositories. Toon does not learn that
an account at the identity provider was closed. Only a new sign-in finds out,
or a platform administrator who deactivates the member in Toon.

A session could last up to 90 days, because every use extended it. Someone who
had left the organisation could therefore keep publishing for months, and a
stolen token stayed usable for just as long.

Rejected:

- 90 days, or 7 days. Signing in once a day is little work, and the shorter
  term limits how long someone can still publish after leaving the
  organisation.
- 24 hours. A session then ends halfway through the next morning, in the
  middle of the work.
- Checking the session at the identity provider on every refresh. Toon would
  have to store that provider's tokens, and the ZAD login server that would
  answer does not see that an SSO Rijk account was closed.
- A shorter term for some commands only. With twelve hours for everything it
  adds a rule and little protection.

## Decision

A CLI session ends twelve hours after `toon login`, as long as an admin
session lasts. Using or refreshing it does not extend it. The term counts from
the moment of login, so it also holds for a session whose stored expiry is
later.

## Consequences

- Members run `toon login` once per working day.
- Work that runs longer than twelve hours on a member's session stops.
  Publishing from CI uses the token of the CI run and has no such limit.
- Someone whose account was closed can still use a session they already have,
  for twelve hours at most. Deactivating the member in Toon ends it at once.

## Revisit when

Toon is told when an account is closed, or the CLI gets tokens that can do
less than their member.
