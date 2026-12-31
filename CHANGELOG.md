# Changelog

Every change to what Toon ships, newest first, in the format of
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). A section is
a CalVer version, the date of its release: `## [2026.10.1]` is the tag
`v2026.10.1`, and a second release on the same day adds `.N`. A pull
request describes its change in a fragment under `changelog.d/`; a
release pull request turns the fragments into the next section here,
and merging it tags the release and sends it to production. How to
write a fragment and the rest of the model are in
[docs/releasing.md](docs/releasing.md).

## [Unreleased]

Merged but not released yet: the fragments in [changelog.d/](changelog.d/README.md).

## [2026.12.31]

### Added

- With `comment-on-pr: "true"`, the `actions/feedback` action also keeps a comment on each open pull request with feedback on its preview: how much is open, in numbers only. While feedback is open, the pull request has the label `toon-feedback`.

### Changed

- The admin interface follows version 0.36 of the design system. The chosen status above the list on a site's "Feedback" tab has a border and a light tint instead of a solid fill.
- The Members tab of a group or site only shows the form and the menus to people who may use them. Everyone else sees who can add someone.

### Fixed

- "Name or email address" on the Members tab of a group or site says that you are no longer signed in, with a "Sign in again" button, or that the search did not work. It used to say "Nobody found".

### Security

- The `actions/publish` and `actions/feedback` actions install a fixed version of uv, which only changes when you move to another commit of the action.

## [2026.12.29]

### Added

- Members can get an email about new feedback. Each member chooses for themselves on their "Profile", on a group's "Settings" tab and under "Feedback settings" on a site's "Feedback" tab. The email names the pages and links to the feedback, without its text, and comes at most once per ten minutes per site.
- Administrators of a group or site can connect a Mattermost channel with an incoming webhook. It gets a post that names the pages and links to the feedback, without its text, at most once per ten minutes per site. "Send test message" shows at once whether the webhook works.
- Operators turn email on with `TOON_SMTP_*` (or the `SMTP_*` variables of ZAD's `send-email` service) and Mattermost with `TOON_FEEDBACK_WEBHOOK_HOSTS`. At most 950 emails a day go out by default, of which 250 about one site. `docs/deploying-on-zad.md` lists the settings.
- The `actions/feedback` action keeps one GitHub issue up to date with how much feedback on a site is open, on the live site and per preview, in numbers only. The `toon-publish` and `toon-feedback` skills offer to add the workflow for it, and set it up once you say yes.
- `toon site mattermost` connects a site to a Mattermost channel from the terminal: it makes the incoming webhook with your own Mattermost token, which it asks for and does not store, and gives Toon the address. Without a channel link it shows what is set. The `toon-feedback` skill sets the channel up with you, and keeps your token out of the conversation. For this, `GET` and `PUT` on `/sites/{group}/{site}/feedback-webhook` accept the CLI token of `toon login`.
- `toon site shielding <group/site> --off` turns "Shield from other sites" off for a site you administer, and `--on` turns it back on.
- Publishing a site that is not public warns, in the admin and in `toon publish`, when "Shield from other sites" makes browsers refuse the site's own module scripts or fonts.
- When Smart App Control on Windows blocks `toon.exe`, a `toon.cmd` can take its place: the documentation has the steps, and the `toon-publish` and `toon-feedback` skills offer to set it up.

### Changed

- A workflow without a site id, from a repository that is not linked, gets one clear answer: `403 CI_REPOSITORY_NOT_TRUSTED`, with the advice to check the address of the site too.
- The CLI cleans up text from the server more thoroughly before it prints it.
- The admin interface runs on patch releases of Vue and Vue Router, and the server on patch releases of FastAPI and python-multipart.
- The admin interface and the feedback editor follow version 0.35 of the design system. When you add a member, a screen reader now announces the suggestion you are on. The collapsible blocks on the Members and Deploy tabs have their arrow on the right and a heading that stands out more.
- On a site's "Feedback" tab the settings, such as who may give feedback, are behind one button, "Feedback settings". A line above it says how they stand.
- Every side panel has a title bar with a Close button that stays in view while you scroll, and shows the title once the heading is out of sight. The New group panel no longer has a Cancel button: Close does the same.
- The publish action installs only the packages the CLI needs, all at pinned versions, and no longer keeps them in the GitHub Actions cache.
- The `toon-publish` skill and the shorter explanation of "Shield from other sites" on the Access tab warn that a site that is not public can stay blank or unstyled for visitors whose browser blocks third-party cookies.
- When your session has ended and a change in the admin is refused, a notification says that you are no longer signed in and offers "Sign in again" in a new tab, so what you typed stays on the page.

### Fixed

- When your email address changes at your organisation, Toon takes over the new one at your next login, once your organisation has verified it. Toon used to keep the address of your first visit to the admin interface.

### Security

- A shielded public site can load its own web fonts, module scripts and data, so a site built with Vite or Astro works without turning "Shield from other sites" off. For that, public content is served with `Access-Control-Allow-Origin: *`, never with credentials.
- "Shield from other sites" shields a site more strictly. A page that is open while an admin turns it on has to be reloaded once.
- A CLI session ends twelve hours after `toon login`, instead of up to 90 days. This holds for existing sessions too: after the update, run `toon login` again if your last login is longer ago.
- A CLI session from `toon login` can now turn a site's shielding from other sites off or on for an admin of that site, and so can a leaked one: revoke it under "Linked CLI sessions" or with `toon logout`. The audit log records each change, and now also a site admin's refused attempt to turn it off in a preview.

## [2026.12.22]

### Added

- The reply to feedback and the reason for pausing the audit purge show how many characters are left once a text comes near the limit.
- A pasted reply to feedback that is too long is no longer cut off: the field says how many characters are too many.
- Feedback on a slide deck or another page that keeps its place in the address, such as `#/7`, records that place: "Show on the site" opens the deck on that slide, the Feedback tab and `toon feedback` show it, and under "My feedback" a pin shows only on its own slide.

### Changed

- The Versions tab loads with the same indicator as the other tabs, and the code of a secret link looks like code elsewhere in the admin.
- The admin interface follows version 0.33 of the design system: buttons, fields and boxes have square corners.
- The feedback button and panel on published sites, the code page and the consent page have square corners too.
- The T in the Toon wordmark is as large as the rest of the name, in the admin and on the API docs page.
- The admin interface runs on Vue 3.5.47 and Vue Router 5.7.
- The suggestions under "Name or email address" show the typed letters in bold.
- The server runs on FastAPI 0.168 and HTTPX 0.29, with patch releases of Pydantic, pydantic-settings and python-multipart.
- The CLI needs HTTPX 0.29, up from 0.28.
- "View" in the menu of a version is a link, so it can be copied or opened with the middle mouse button.
- The content volume on the platform page shows Used, Available and Total on rows of their own, and they add up.

### Fixed

- Choosing a tab of a site or a group no longer scrolls the page, also when the tab takes a moment to load, and the keyboard focus stays on the tab.
- The breadcrumb path on a site's pages shows the site's name instead of its address.

### Security

- The container image moves to a patched Python base, closing HIGH advisories in glibc,
  OpenSSL, zstd, zlib and shadow-utils.

## [2026.11.20]

### Added

- With "Allow feedback" on the new "Feedback" tab, visitors of a site point at a spot, an area or a text on a page and send a remark with a screenshot, which the site team reads, answers and resolves there, with `toon feedback` or through the `toon-feedback` skill of the `toon` plugin.
- Feedback and the replies to it show basic Markdown: paragraphs, lists, code, bold and italic, quotes and links. HTML stays text, and a link always shows the address it goes to. Visitors write their feedback and replies in an editor that shows the Markdown formatted as it is typed.
- A preview with open feedback links to it on the "Previews" tab, and feedback given on an earlier version than the one shown now is marked "Earlier version".
- A feedback item opens in a wider sheet, and on a page of its own with "Open as page".
- The admin API for site feedback: `GET /sites/{group}/{site}/feedback`, `GET` and `DELETE /sites/{group}/{site}/feedback/{id}` with `GET .../screenshot`, `PUT .../status` and `POST .../replies` under it, `PUT /sites/{group}/{site}/feedback-settings`, and `feedbackEnabled`, `feedbackIdentity`, `feedbackLive` and `openFeedbackCount` on sites.
- `openFeedbackCount` on previews, and `currentVersion` on feedback items.
- Optional `TOON_FEEDBACK_*` settings tune the screenshot limit and the retention of site feedback, and `TOON_RATELIMIT_FEEDBACK_*` the rate limit under `/-/feedback/` on the content host, all listed in `docs/deploying-on-zad.md`.
- `TOON_ENVIRONMENT=preview` runs Toon as a pull request preview: production's
  requirements, demo data on an empty database, an editor role in the demo
  group on first sign-in, and shielding that only a platform administrator
  can turn off.

### Changed

- The privacy statement on `/-/privacy` now also describes site feedback: what it keeps, how long and who it is for.
- A path in an uploaded bundle may be at most 1024 bytes long, and the headers of one entry in a `.tar.gz` at most 64 KiB, not counting the extended attributes `tar` on a Mac adds.
- A `.tar.gz` bundle may not contain sparse files, and an entry whose size does not match its data is refused.
- The admin API refuses an unknown field with a 422 in a body that only arrives over an admin session (the admin interface, or a platform admin calling the API by hand), instead of ignoring it. Bodies the CLI sends still ignore one.

### Security

- The content host takes site feedback under `/-/feedback/`, where the widget API answers any origin with `Access-Control-Allow-Origin: *` and accepts writes only under a sealed page token, and the pages of a site with feedback on get an injected script.
- A CLI session from `toon login`, also one linked before this release, can now read, mark and answer site feedback (`toon feedback`), including the names, e-mail addresses and screenshots its member's roles show. Deleting feedback and changing the feedback settings stay in the admin.
- The widget's text editor runs in a sandboxed frame from `/-/feedback/editor.<hash>.html` on the content host, with a policy of its own and no `frame-ancestors`, so any page can frame it and gets an empty editor.
- Accepted risk: on a site with the shielding from other sites off, another site without it can read a page's token and, for its twelve hours, send feedback in the name of a visitor who consented, and read, reply to and delete that visitor's own feedback.
- In CI the CLI writes the mask command for its ID token escaped as GitHub Actions expects, and at once, so the runner masks the token before anything else can print it.

## [2026.11.15]

### Added

- During a security incident a platform administrator can hold the nightly audit purge with "Pause purge" on the platform page and lift it with "Resume purge", without a restart. The database refuses every delete while the hold is on, and every platform administrator sees a warning on the other admin pages.

### Changed

- The reason for an audit lookup or IP reveal is refused only when it holds an e-mail address, no longer for any `@`, so a mention like `@team-security` is accepted.
- Visit data, sign-in moments and the SSO details of content viewers are now kept 180 days instead of 90, as BIO2 8.15.04 asks of logging that must cover attackers who stay inside for months.
- When `toon` refuses a host or a repository, the message names where the value came from (`--host`, `TOON_HOST`, your last login, the repository argument or the git remote `origin`) and how to fix it.
- The admin runs on design system 0.24.0, with rounder corners and small controls 2px taller.
- The pull request comment of the publish action opens with a visible heading that names the preview and the site, instead of a hidden HTML marker, so it reads cleanly where it is quoted or forwarded. The link stands on its own line, and teardown writes "Removed.". A comment from before the rename to Toon is no longer found, so a pull request open since then gets a new one.
- The "Content volume" block on the platform page no longer shows a "Reserve" row. The warning when a deploy of the maximum size would cross the reserve stays.

### Removed

- The setting `TOON_STORE_COMPRESSED` is gone: a deploy always keeps its text files compressed, and the container no longer puts compressed-only files back at start. A leftover `TOON_STORE_COMPRESSED` is ignored. To roll back past compression, go back to 2026.11.11 first and follow its rollback steps.

### Fixed

- The app now deletes audit log entries and the SSO details of content viewers past their retention every night at 04:00 UTC, right after publishing the audit chain head to the log. Until now nothing purged them on production.
- The English admin now shows the design system's own English wherever its components add text themselves, such as on a busy button.
- The fold-out boxes on a site's Members and Deploy tabs have their border again.
- `toon site link` stops with an error line and exit code 2 instead of a traceback for a repository URL that cannot be parsed, such as one with a bracket that is never closed.
- `toon login` stops with an error line instead of a traceback when the server's sign-in URL has a port that cannot be read.

### Security

- When the browser sends the content anchor cookie more than once, logging out on the content host and logging in there again end every content session a correctly signed value names, not only the last one, and opening another site goes through the identity provider instead of reusing the session.
- The CLI refuses a host with a query, a fragment or an `@` after the host name, so a password of digits, as in `https://user:12345#@host`, no longer passes for the port and ends up in every message that names the host.
- `toon site link` no longer repeats the repository in its error messages, so a token in the URL of the git remote `origin` stays out of the output.
- A preview ref or a slug that ends in a line break is refused, by the server and by the CLI.

## [2026.11.11]

### Changed

- The admin runs on design system 0.21.1, and the new texts of the file field, validation list, menu and split button are translated.

### Security

- ID tokens are checked by joserfc 1.8, which also refuses unprotected critical headers and boolean or non-finite time claims.
- The image ships patched apt (CVE-2026-109518) and zlib (CVE-2026-76844, CVE-2026-85091).

## [2026.11.4]

### Changed

- The comments in the workflow and command examples on the "Deploy" tab are in English, also in the Dutch interface.

### Removed

- The server no longer reads `PLAK_<NAME>` variables and no longer warns about
  them at startup: every setting is a `TOON_<NAME>` variable.
- The CLI no longer reads `PLAK_HOST`, `PLAK_SITE_ID`, `PLAK_ACCESS_TOKEN` and
  `PLAK_CONFIG_DIR`: use `TOON_HOST`, `TOON_SITE_ID`, `TOON_ACCESS_TOKEN` and
  `TOON_CONFIG_DIR`.

### Fixed

- A screen reader reads the name in the header of the API docs as one word, "Toon", instead of as "T" and "oon".
- A host the CLI cannot use, such as one with a port that is no number or a bracket that is never closed, stops with an error line and exit code 2 instead of a traceback.
- The browser tab of the landing page is titled "Toon" for a visitor who is not signed in, no longer "Overview - Toon".
- Dutch messages name a role by its Dutch label instead of the English identifier, and English messages say "admin" instead of the Dutch word "beheer".

## [2026.11.2.1]

### Changed

- Plak is now called Toon, at `toon.rijks.app` and `beheer.toon.rijks.app`. The
  old addresses redirect, so links keep working. A visitor who came in through a
  secret link opens the full link once more.
- A site built with absolute URLs on `https://plak.rijks.app` has to be built and
  published again, because files it loads from the old host are blocked.
- Everyone signs in again once, and each machine runs `toon login`, because a CLI
  session from before the rename no longer works. "Linked CLI sessions" lists it
  until it expires, at most 30 days later.
- The CLI is the `toon` command instead of `plak`, and `toon --version` prints
  `toon-cli` and the version. An old CLI stops with an error that names the new host.
- The action is `DigiGilde/toon/actions/publish`, and a workflow changes its
  `uses:` line and its `host`.
- The action and the CLI translate the two old DigiGilde hosts to the new ones
  and warn on stderr, so a workflow that only changed its `uses:` line keeps
  publishing.
- The CLI reads `TOON_HOST`, `TOON_SITE_ID`, `TOON_ACCESS_TOKEN` and
  `TOON_CONFIG_DIR`, and falls back to the `PLAK_` name of each.
- The Claude Code plugin and its marketplace are `toon`, installed with
  `/plugin install toon@toon`.
- The skill checks that `toon` is this CLI and not the CLI of the TOON data
  format.
- Pull request comments and GitHub deployments that an earlier version made are
  still found and updated.

### Security

- The publish action only updates a pull request comment written by a bot or by the account behind its token, so another person's comment no longer carries the deploy link under their name.
- The publish action always reports to GitHub with its own code, where a `toon_cli/github.py` in the checked-out repository used to run instead, with the token.

## [2026.11.2]

### Changed

- The preamble of `security.txt` says NCSC-NL is the central reporting point, no longer that it remains so.
- The server reads its settings from `TOON_<NAME>` variables.
- The `PLAK_<NAME>` names keep working for now, and at startup the app logs a
  warning that names every `PLAK_` variable still in use.
- A second warning names a `PLAK_` audit secret whose value the `TOON_` names
  neither hold nor list as previous, so a wrong value shows before the old one
  is removed.
- New audit chain heads say `toon-audit-chain-checkpoint/3` as their format, and
  lines in the older `plak-audit-chain-checkpoint/3` format still verify.
- The image build argument is `TOON_VERSION` instead of `PLAK_VERSION`.

## [2026.11.1]

### Added

- A group admin can change a group's address, and a site admin a site's
  address. The old address redirects whoever may see the site through the
  30th day, can be taken back until then, and is free for others after the
  nightly cleanup.
- A group admin can give a site an address that another site in the group
  recently gave up, which ends that site's redirect at once.
- The Deploy tab of a site names the old addresses its workflows may still
  hold, after a change of the site's address or its group's.
- The API for it: `PUT /groups/{group}/slug` and `PUT /sites/{group}/{site}/slug`,
  `previousSlugs` on groups and sites, and `slugRedirectDays` on `/me`.
- "Choose a folder" on a site's Overview tab picks a whole folder to publish
  without dragging it.
- `PLAK_OPERATOR_NAME` and `PLAK_OPERATOR_EMAIL` name the organisation that
  runs an installation and how to reach it, on the privacy and accessibility
  pages and at `GET /-/api/v1/operator`.
- `PLAK_STORE_COMPRESSED=false` keeps new deploys uncompressed and puts stored files back
  uncompressed at start, so the app can be rolled back to a release from before compression.

### Changed

- Creating a group or site answers `SLUG_EXISTS` also for a slug that was
  recently the address of another group or site.
- The creation budget of 20 per hour counts changes of address as well.
- The audit log filters on group and site also find a change of address by
  its old slug, and a group's change by each of its sites.
- The API knows only the current address of a group or site: an old one
  answers 404, also to a workflow.
- A repository link that still took workflows without the site id requires
  it once its site or group gets another address.
- `plak publish` streams the bundle from a temporary file instead of
  holding it in memory three times.
- The CLI reuses one connection per run, and retries once, after a
  second, a token refresh that never reached the server, a preview
  removal, and the CI token request. A publish is never retried.
- The privacy and accessibility statements are the standard statements of
  the software, for any installation: they name its operator and address,
  the rights and where to complain, and no longer claim that an
  organisation is stored.
- Text files are stored compressed, so a version published from now on takes up less of the site's storage and quota.
- Published sites load faster: HTML, CSS, JavaScript and other text files are sent compressed with brotli or gzip.
- An empty group now shows a "Publish a site" button in its empty state, on the group page and on the overview, for members who may publish there.
- The admin pages load with fewer database round trips, and an admin request
  no longer writes to the database. A member's last login is now the moment
  they signed in, not their latest request.
- Large files on a published site and large deploys go through in fewer,
  bigger reads.
- The platform member list shows when someone was last active: the later of
  their last sign-in and their last use of a CLI session.
- Creating a new site takes what publishing a new version takes: a folder, the
  loose contents of a folder, an archive or a single HTML file, dragged or
  chosen with "Choose a folder", in the sheet and on the Overview and Group
  pages. A refused drop on those pages now opens the sheet and explains there.
- A bundle with `_encoded` in the root of the site is refused, like `_preview` and `_version`.
- The NCSC-NL routes in `security.txt` (preamble, `Policy` and `Contact`
  lines) now appear only with `PLAK_SECURITY_TXT_NCSC=true`, so an
  installation outside the central government no longer points reporters
  at NCSC-NL.
- `security.txt` takes its mail `Contact` from `PLAK_OPERATOR_EMAIL`, after
  the GitHub advisory form, so security reports about an installation reach
  the organisation that runs it. Without the setting the file has no mail
  line of its own.
- A page view on a published site costs one database query where it took
  up to four, and redeeming a secret link checks the key once.
- The admin runs on design system 0.13.2: the status bar at 200% text and
  the form buttons (a row on wide screens, stacked on narrow ones) follow
  the new defaults.
- The admin is set in Inter instead of the system font, so text looks the
  same on every computer.
- A screen reader hears "other website" after a link to
  a published site or another domain.
- The file field is one button across its whole width, and shows a chosen
  file with the icon of its format. While something is dragged, the field
  of a site says "Drag the file or folder here".
- On a narrow screen, the tabs of a site or a group that do not fit go
  behind a "More tabs" button instead of scrolling sideways.

### Deprecated

- `storageRef` on a version in the admin API is deprecated and goes away in API 2.

### Fixed

- After a navigation inside the admin, focus moves to the page heading (or
  the tab content) and a screen reader hears the page title.
- The browser tab title follows a language switch at once.
- The approve and deny buttons of the CLI link page and the actions in the
  platform members and versions menus are no longer disabled. A second
  click while busy is ignored, and a blocked member action explains why.
- Adding or changing a site role for a member without a verified e-mail
  address answers with that member, not with another member without one.
- Published sites keep answering while old versions are removed from disk,
  for example when a preview is redeployed or a site is deleted.
- Dragging the contents of a folder instead of the folder itself reports
  "3 files packed" instead of a folder "site" that does not exist,
  and a refusal speaks of "these files".
- On "Platform administration", a member whose account carries no name is
  listed by email address at the size of the rest of the row, instead of in
  small supporting text.
- A new group on the overview can be chosen in the publish sheet straight away, without a reload.
- "Publish version" waits while a new folder is being read or packed, instead of
  publishing the file that was chosen before it.
- A refused upload leaves nothing chosen, so "Publish version" and "Put online" can no
  longer publish the file that was chosen before it.
- One failed read of who is logged in no longer makes every later page of
  the admin fail until a reload.
- The code page for a secret link shows its introduction in the normal text
  colour instead of grey, announces a wrong code with "Error:"
  before the message, and links the accessibility statement.
- The site pages fetch the group once instead of once per tab, and a slow
  answer no longer overwrites a newer one when you switch quickly.

### Security

- The audit pepper and the IP key can be rotated without losing the ability to
  look up or decrypt older audit rows: `PLAK_AUDIT_PEPPER_PREVIOUS` and
  `PLAK_AUDIT_IP_KEY_PREVIOUS` hold comma-separated lists of earlier values,
  and `actor-pseudonym` returns the pseudonyms under earlier peppers as
  `previousPseudonyms`.
- Plak fetches the signing keys and the discovery document of the identity
  provider again every hour, so a key the provider withdraws stops being
  trusted without a restart.
- A CI ID token that carries a `jti` (GitHub) is accepted once. A second use
  within its lifetime is refused, and the audit log records it as
  `CI_TOKEN_REPLAYED` instead of `CI_TOKEN_INVALID`.
- A non-admin reaching the platform member routes is refused and audited
  before a malformed request is looked at.
- JSON and other non-HTML answers of the admin host carry `Referrer-Policy`
  and `X-Frame-Options`.
- Content of a site that is not public, and every view of an older version,
  is no longer stored in the browser. A page of another site without
  "Shield from other sites" could read it from the cache, past the access
  check, also after the visitor had lost access. Restricted sites load
  their files again on every page.
- The container image declares its user as the numeric `1000:1000`, so a
  Kubernetes `runAsNonRoot` check can verify it.
- The publish action runs the CLI with `uv run --locked`, so it fails
  instead of resolving dependencies the lockfile does not pin.

## [2026.10.31]

### Added

- `site-id` for the publish action and `--site-id` for the CLI, and the
  site id on the Deploy tab and in the API.
- A group admin can change a group's name and a site admin a site's title,
  on the group's and the site's Settings tab, saved without a button. The
  audit log keeps the previous name or title.

### Changed

- A new repository link requires the site id, and so does every existing
  link of a repository that is linked to several sites: a workflow of such
  a repository publishes again once it names the site id. Other existing
  links keep working without it until another repository is linked or a
  site admin requires it.
- Versions are stored under the site's id, so a site created again under a
  deleted name starts empty. The upgrade moves the existing directories and
  needs the content volume. After it, the previous image no longer starts.
- The summary under an access choice no longer repeats the option just
  chosen, on a site's Access tab, in the publish sheet and for a group's
  default access. A warning says when nobody can view the site, and the
  publish sheet only says what happens after publishing.
- On a group's Settings tab the secret links and invitees switches of the
  default access sit under their own "Uitzonderingen" heading.
- The What's new page no longer opens with the version you use; the footer
  shows it.
- The root of the content host redirects to the landing page of the admin
  environment, which now also says where the name comes from and lets a
  visitor without an account switch between Dutch and English.
- The header of the API docs uses the colours, wordmark and text sizes of the
  admin environment, in light and in dark mode.
- The admin environment uses the system font instead of RijksSans, which is
  licensed for Rijksoverheid publications only.
- On ZAD the content volume is 10Gi and a site may again hold 500 MiB
  across all its versions, the `PLAK_SITE_MAX_BYTES` default.
- The image runs Python 3.15 on Debian 13 (trixie), without pip.
- Deleting a site moved from the site's Overview tab to its new Settings tab.

### Fixed

- Production runs the image its release names. It ran a build of the same
  commit without its version, so the footer showed "Wat is er nieuw"
  instead of the version.
- Files left behind by an interrupted publish, cleanup or delete no longer
  count against a site's storage quota: the nightly cleanup sets them aside
  and removes them a week later.
- A lone surrogate in a group name, site title, identifier, secret link
  label or audit lookup reason is refused with a 422 instead of a server
  error.

### Security

- On the content host a HEAD request gets the headers of the GET instead
  of a 405, under the same gate and audit, so link checkers and monitors
  see what a browser sees. The admin host and the login paths are
  unchanged.
- The image patches OpenSSL (CVE-2026-84782) and moves certifi to
  2026.10.23 (PYSEC-2026-4320), also in the CLI; the SPA builds with
  vite 8.3.5 and undici 8.12.3.
- joserfc moves to 1.7.7, which rejects an oversized token before it
  splits it (GHSA-9pg5-8c7x-5hfx).
- pyasn1 moves to 0.6.5 (CVE-2026-119194, CVE-2026-119195, CVE-2026-119196,
  CVE-2026-119197).
- The SPA's tests run with glob 14.0.3 (GHSA-3g3m-2fjr-6pw4) and minimatch
  11.0.3 (GHSA-g3hv-75wg-m249).
- A page never sees a secret link that was not meant for it: Plak takes a
  `key` in the shape of a secret link out of the address before it answers,
  also one a mail client cut short and also on a refusal, and refuses
  service worker scripts, which could read a link before Plak does.
- A workflow that names its site id publishes only to that site: Plak
  accepts a CI token bound to it, so a renamed, deleted or mistyped
  address can no longer send its build to someone else's site.

## [2026.10.7]

### Security

- The container runs on a Python base image with patched Perl packages
  (CVE-2026-13221, CVE-2026-8376, CVE-2026-42496 and four more), and the
  admin build uses source-map-js 1.2.2 (GHSA-68fv-2mgg-jv7q).
- Published sites may run WebAssembly (`'wasm-unsafe-eval'`), so a
  Pagefind search works on a site with "Shield from other sites" off;
  JavaScript `eval()` stays blocked.
- A 304 carries the same content CSP and Referrer-Policy as the full
  answer, so turning a site switch or secret links on or off reaches pages
  a visitor already has in their cache.
- The front page, the code page for a secret link and the neutral 404 on
  the content host run no script and admit only their own stylesheet, by
  hash, instead of sharing the published sites' policy.

### Changed

- The publish action's pull request comment calls the version it shows
  "Plak version": Plak's id for that upload, next to the commit.

## [2026.10.4]

### Added

- A public What's new page at `/-/whats-new`, linked from the footer
  next to the Plak version.
- `plak --version`. The CLI stops with an upgrade hint when the server
  speaks a newer major API version; `plak logout` then still forgets the
  local session.
- The Plak CLI runs on Windows, with the session in Windows Credential
  Manager or else in `%APPDATA%\plak\hosts.json`.
- A deploy answers with the `url` where it can be seen and who may see
  it; `plak publish` ends with that URL and the version, and the publish
  action passes the URL on as an output and in the job summary.
- The publish action can show a preview on its pull request, as a GitHub
  deployment, as a comment with the link and whether it needs a sign-in,
  or both; it skips pull requests opened by bots by default.
- Every night Plak removes the live versions a site no longer keeps: the
  current one and five before it by default (`PLAK_LIVE_VERSIONS_KEPT`),
  another number per site on the Versions tab, which also shows the
  site's usage. A site no longer gets stuck on its storage quota.
- `GET /-/healthz` on the admin host replaces the unreachable `/healthz`:
  `ok`, `degraded` or `fail` (503, no database), naming the failing
  checks, among them a nearly full content volume and, in production, an
  unmounted content root. Low space also logs an ERROR at most once an
  hour, and "Platformbeheer" shows how full the volume is.
- The Deploy tab marks a repository whose IDs were entered by hand "Nog
  niet bevestigd" (not confirmed yet) until its first deploy confirms
  them; the API returns `idsConfirmed`.

### Changed

- The publish action lives at `actions/publish` and needs no `host` for
  the DigiGilde instance; the Claude Code skill is `plak-publish`. A
  workflow changes the path when it moves its pin.
- On ZAD a site may hold 200 MiB across all its versions
  (`PLAK_SITE_MAX_BYTES`), down from the 500 MiB default, because a ZAD
  volume is capped at 1Gi.
- `plak preview-remove` reports the removal on stderr, like the CLI's
  other messages for people.
- The API documentation and the OpenAPI schema are in English, and in
  Dutch through a switch on the page, the language on your profile or
  `Accept-Language`.
- The `API-Version` header follows the API from release to release: the
  minor goes up when a release adds to it, the patch when it changes it
  otherwise.

### Fixed

- The repository form on a site's Deploy tab closes when you switch to
  another site.
- When `plak site link` finds no repository, or GitHub's anonymous lookup
  limit is used up, the CLI says why `gh` gave no IDs and what to do.

### Security

- A version published from CI shows as its origin the repository its
  signed token names, not the name typed on the site's link. A renamed
  repository's new name replaces the old one on the Deploy tab, logged as
  `site_repository_rename`.

## [2026.9.30]

The first tagged version: what ran in production on 30 September 2026.

### Added

- Publish a static site under `/{group}/{site}/`, with a live version,
  previews and earlier versions to look back at.
- Five access levels per site: public, secret link, SSO Rijk, group
  members and invitees by email address, with an override per preview.
- The Plak CLI (`plak`): log in with a device code, create groups and
  sites, link a repository and publish, all from the terminal.
- The `publiceer` action for GitHub Actions and Forgejo Actions, which
  publishes without a secret on an OIDC token from the linked repository.
- The Plak plugin for Claude Code, which publishes a preview by default
  and goes live only when you ask for it.
- The admin at `/admin`, in Dutch and English, for groups, sites,
  members, access, previews, versions and deploys.
- Login through SSO Rijk, with sessions that are rechecked at the
  identity provider and end on a back-channel logout.
- An append-only audit log with a hash chain, pseudonymised actors and
  encrypted IP addresses.
- Deployment on ZAD as one component, from an image that is scanned by
  Trivy and carries SBOM and provenance attestations.

[Unreleased]: https://github.com/DigiGilde/toon/compare/v2026.12.31...HEAD
[2026.12.31]: https://github.com/DigiGilde/toon/compare/v2026.12.29...v2026.12.31
[2026.12.29]: https://github.com/DigiGilde/toon/compare/v2026.12.22...v2026.12.29
[2026.12.22]: https://github.com/DigiGilde/toon/compare/v2026.11.20...v2026.12.22
[2026.11.20]: https://github.com/DigiGilde/toon/compare/v2026.11.15...v2026.11.20
[2026.11.15]: https://github.com/DigiGilde/toon/compare/v2026.11.11...v2026.11.15
[2026.11.11]: https://github.com/DigiGilde/toon/compare/v2026.11.4...v2026.11.11
[2026.11.4]: https://github.com/DigiGilde/toon/compare/v2026.11.2.1...v2026.11.4
[2026.11.2.1]: https://github.com/DigiGilde/toon/compare/v2026.11.2...v2026.11.2.1
[2026.11.2]: https://github.com/DigiGilde/toon/compare/v2026.11.1...v2026.11.2
[2026.11.1]: https://github.com/DigiGilde/toon/compare/v2026.10.31...v2026.11.1
[2026.10.31]: https://github.com/DigiGilde/toon/compare/v2026.10.7...v2026.10.31
[2026.10.7]: https://github.com/DigiGilde/toon/compare/v2026.10.4...v2026.10.7
[2026.10.4]: https://github.com/DigiGilde/toon/compare/v2026.9.30...v2026.10.4
[2026.9.30]: https://github.com/DigiGilde/toon/releases/tag/v2026.9.30
