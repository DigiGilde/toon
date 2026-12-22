# TDR-0024: The CLI sets the Mattermost channel, with a token Toon never sees

- Status: Accepted
- Date: 2026-12-22

## Context

TDR-0023 announces new feedback through a Mattermost incoming webhook that a
site admin makes in Mattermost and pastes in Toon. Mattermost's API can make
that webhook with the admin's own token, which saves the steps in between.
Many people work with Toon through Claude, so the route has to work from a
conversation too.

Two things made this a decision:

- **The token.** A Mattermost token acts as the person in all of Mattermost.
  Toon could take it and make the webhook itself, but would then handle a
  secret far wider than the one webhook it needs. An argument of a command
  ends up in the shell history and the process list, and a token typed in a
  conversation with an assistant stays in its history.
- **The CLI token of Toon.** It could read, mark and answer feedback, and
  change no setting of it (`docs/design.md` §16.11). Setting a webhook sends
  what comes in later somewhere else, also after the token is revoked.

## Decision

`toon site mattermost` makes the webhook from the admin's own machine, and
Toon gets its address only.

- **The Mattermost token stays between the admin and Mattermost.** The CLI
  reads it from a hidden prompt or from `MATTERMOST_TOKEN`, never from an
  argument, and does not store it. Without a terminal to hide it in, it
  refuses. An assistant prepares the command and the person runs it in a
  terminal of their own.
- **The CLI token of Toon may read and set the webhook of a site**, with the
  same role as the session. The webhook of a group, and removing one, stay in
  the admin interface.
- **Toon tells a site or group admin which hosts the operator allows**
  (`allowedHosts`), with the path of the Mattermost server where the list
  names one, and the CLI sends the token to no other server or path.

## Consequences

- A stolen CLI token of a site admin can have the posts about that site, with
  the pages that got feedback, go to a channel of the thief's choice, on a
  server the operator lists. Each change
  is in the audit log with the CLI session, and the Feedback tab shows the
  host. `docs/security.md` carries this as accepted.
- Making a webhook takes the right to manage incoming webhooks in the
  Mattermost team, which by default only team and system admins have, and a
  token, which a system admin may have turned off. Pasting a webhook in the
  admin interface stays for everyone else.
- The hosts in `TOON_FEEDBACK_WEBHOOK_HOSTS` are no secret for whoever is
  admin of a site or a group.
- Replacing a channel leaves the old webhook in Mattermost: Toon never gives
  its address back, so the CLI cannot remove it and says so.

## Revisit when

Mattermost offers a token that can do no more than make a webhook, or people
ask to set the channel of a group from the CLI.
