# TDR-0023: Notify of new feedback by email and in Mattermost

- Status: Accepted
- Date: 2026-12-24

## Context

`docs/design.md` §14 listed notifications of new feedback, by mail, in
Mattermost or otherwise, and email notification in general, as out of
scope. A site team then only learns of feedback by opening the Feedback
tab, so feedback on a preview under review waits until someone looks.

Three questions decided the shape:

- **Who gets an email.** Toon could mail every editor or admin of a site
  by role. A role says what someone may do, not what they want in their
  inbox, and a group admin of twenty sites would get mail about all of
  them.
- **What a message carries.** The comment is what makes a message worth
  reading, and it comes from a visitor, possibly anonymous. An inbox is
  forwarded and a channel is read by everyone in it, and both keep what
  they got after Toon has deleted the feedback.
- **How often.** Feedback comes in bursts, during a review or after a
  link is shared. ZAD's `send-email` service lets a deployment send 1000
  messages a day by default, shared by every site of the installation, so a burst or an anonymous flood on one site could
  silence email for all of them.

## Decision

Toon notifies of new feedback, on the live site and on previews, by
email and through a Mattermost incoming webhook (`docs/design.md`
§16.16):

- **Each member chooses email for themselves**, on a site, on a group or
  on their profile; the narrowest level that is set wins and nothing set
  is no email. Recipients are decided when a message is sent: active,
  allowed to read the site's feedback, with an address the IdP verified,
  and never about their own feedback.
- **An email carries metadata only** (site, page, kind, time, whether a
  screenshot came with it) and a link per item. No comment, no submitter.
- **A Mattermost post carries metadata only**, like the email: the title
  of the site and, per item, the kind, the page, the live site or the
  preview, and a link. No comment, no submitter. A site admin sets the
  site's webhook, a group admin the group's, and a site without one posts
  to its group's. They can send a test message, and saving a webhook sends
  none: a change of the language alone would post in the channel too.
- **Both are off by default.** An installation without an SMTP host sends
  no email, and one without listed hosts posts nothing.
- **Both are batched per site over 10 minutes.** Each window is a setting
  of its own, and 0 is one message per item. The daily email cap (950
  by default, just under what ZAD allows) is counted in the database. One
  site gets at most 250 emails a day, or a third of the cap where that is
  less, and one member at most 50, so one site cannot silence email for
  the others.
- **The webhook URL is stored as it is**, write-only in the API, and Toon
  posts only to hosts the operator lists in
  `TOON_FEEDBACK_WEBHOOK_HOSTS`, below the path of the server when the
  list names one, and there only to the path of an incoming webhook.

## Consequences

- Batching keeps a burst to one email per member per site per window,
  well under the daily budget. The cap stops email, not
  Mattermost, if it is reached anyway.
- One post per item would fill a channel during a review. A batch lists
  its items in one post, and the channel hears of new feedback up to 10
  minutes later.
- Everyone in the channel reads the names of the pages, also of a site
  with restricted access.
- A comment is read in Toon only, by who may read it there, and no copy
  of it stays behind in an inbox or a channel. The price is that the team
  opens Toon to see what a message is about.
- The webhook URL is a secret in the database like the rest of its
  content, not encrypted: Toon has no key for it, and the one AES key it
  has (`TOON_AUDIT_IP_KEY`) belongs to the audit log and rotates on its
  own terms. A database dump gives whoever holds it the power to post
  in those channels.
- Email depends on ZAD's relay, whose certificate is self-signed today, so
  production runs with `TOON_SMTP_TLS=none` inside the cluster until Toon
  can verify it.
- `docs/design.md` §14 no longer lists notifications of new feedback as
  out of scope. Inviting someone still sends no mail.

## Revisit when

ZAD's relay has a certificate Toon can verify (switch `TOON_SMTP_TLS`
to `starttls`), or the daily cap is reached in practice.
