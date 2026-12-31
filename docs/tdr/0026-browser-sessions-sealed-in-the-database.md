# TDR-0026: Browser sessions sealed in the database

- Status: Accepted
- Date: 2026-12-31

## Context

Toon kept the sessions of the admin and of restricted sites in process
memory. One replica runs, so that was enough, and no token of the
identity provider was ever stored. But every rollout and every restart
signed everyone out: members, visitors, and people writing feedback with
their account.

A session has to keep its refresh token. Without it Toon cannot ask the
identity provider every fifteen minutes whether the account is still
allowed in (`docs/security.md`, "Session lifetime and logout").

Rejected:

- Leaving it as it was. Signing in again is one click and what was typed
  in the admin stays, but it returns with every release.
- Only a hash of the session id in the database. The refresh token is
  then gone after a restart, and someone blocked at the identity provider
  stays signed in for up to twelve hours.
- The whole session in the cookie. Toon can then no longer end a
  session, not on logout and not when the identity provider asks for it.
- A key of its own for the sessions. It sits in the same pod as
  `TOON_SESSION_SECRET` and leaks with it, so it adds a secret to manage
  and no protection.
- One table together with `cli_sessions`. They share only the moment they
  began. A CLI session belongs to a member, holds hashes of Toon's own
  tokens, and the database decides on it. A browser session can be of a
  visitor who is no member, and its row is a copy of what memory holds. The
  cleanup of those copies could then also delete CLI sessions.

## Decision

Memory still decides who is signed in. The table `browser_sessions`
follows it and is read once, at startup. A row holds the SHA-256 of the
session id, the moment of login, and the session sealed with AES-256-GCM
under a key derived from `TOON_SESSION_SECRET`. The twelve hours after
login stay the limit. A session read back is checked at the identity
provider on its first request. One that cannot be checked, because it has
no refresh token or the checks are off (`TOON_IDP_RECHECK_SECONDS=0`), is
not read back.

## Consequences

- A rollout or a restart signs nobody out. Someone in the middle of
  signing in at that moment has to start again.
- Tokens of the identity provider are now stored, sealed. The database or
  a backup alone gives how many sessions there are and when they began.
  `TOON_SESSION_SECRET` alone gives no session either, because the session
  has to exist. Whoever has both can take over the sessions that still run,
  until twelve hours after login, and can read the name, the email address
  and the refresh token of every session in the backup for as long as it
  exists. The identity provider decides how long such a token works.
- A restart no longer ends all sessions during an incident. Replacing
  `TOON_SESSION_SECRET` does, and visitors with a secret link then open
  their link again.
- A session that ended can come back if its row does: from a database
  backup put back within twelve hours, or because the database was out of
  reach from the moment someone signed out until Toon stopped. It takes the
  old cookie, which signing out removes from the browser, and an identity
  provider that still confirms the session. If the provider is out of reach
  itself, the session stays until it answers, as it does without a restart.
- Toon still has to run as one replica. A second process on the same
  database would delete the sessions of the first.
- If the sessions cannot be read at startup, everyone signs in again. The
  same happens once when a release changes the fields of a session.
- BIO2 1.3 (Staatscourant 2026, 7416), mandatory for the government: it
  has no measure on whether sessions survive a restart. This encryption
  does belong in the inventory of 8.24.02, and its strength follows the
  current advice of the NCSC (8.24.04).
- The NL GOV profile for OpenID Connect 1.0.1 says nothing on how an
  application stores sessions or tokens. The OWASP Session Management
  Cheat Sheet, which is advice, asks for restricted access to the session
  store and encryption of sensitive session data and of backups.

## Revisit when

Toon has to run more than one replica, or ZAD offers a place for secrets
outside the pod.
