# Deploying on ZAD

From nothing to a running Toon on ZAD (Zelfservice voor Applicatie
Deployment, self-service application deployment, the RijksICTGilde platform).
The example project file is in `deploy/toon-project.example.yaml`; the
workflows in `.github/workflows/` do the build and the rollout.

**Status: in production, as a beta.** Toon runs on ZAD. This document describes
the route as it follows from the ZAD project schema, the service catalogue and
the platform documentation, with the open questions named explicitly in §10.

## 1. The model in brief

ZAD does not accept Kubernetes manifests. A project is one declarative YAML
file with four concepts:

- **project**: the administrative unit, with members, domains and secrets.
- **dienst** (service): something the platform delivers and that gives you
  variables: `publish-on-web`, `postgresql-database`, `persistent-storage`,
  `minio-storage`, `keycloak`.
- **component**: a slot with a port, resources and services, without an image.
  Exactly one container per component; sidecars are added by the platform only.
- **deployment**: an environment (`productie`) that fixes an image and a web
  address per component.

Toon fits in there as **one component**. The app serves the content, the admin
SPA and the host separation itself, so no nginx sidecar and no shared volume
are needed. On every deploy CI sets only the image of that component.

## 2. Requesting a project

1. Request a ZAD project through the portal or `zadctl project create`. The
   platform assigns a project key (the `project-id` that CI uses).
2. Put the administrators of Toon in as project members (`users:` in the
   project file, role `admin`).
3. Create an API key for CI and keep it as the secret `ZAD_API_KEY` of the
   GitHub environment `productie`, which admits release tags only. A job
   reads an environment secret only when it names the environment, and only
   the release App can create a `v*` tag (the tag rulesets in
   `docs/releasing.md`), so no other run gets the key. Name the rule's type:
   a branch rule `v*` would admit a branch of that name and refuse the tag.

   ```bash
   gh api --method PUT repos/DigiGilde/toon/environments/productie \
     -F 'deployment_branch_policy[protected_branches]=false' \
     -F 'deployment_branch_policy[custom_branch_policies]=true'
   gh api --method POST repos/DigiGilde/toon/environments/productie/deployment-branch-policies \
     -f name='v*' -f type=tag
   gh secret set ZAD_API_KEY --env productie --repo DigiGilde/toon
   ```

   Set the project key as the repository variable `ZAD_PROJECT_ID`.

## 3. Getting the domain and subdomain approved

Toon needs two hostnames on one component:

| Host | What is there |
|---|---|
| `beheer.toon.<domain>` | the admin SPA, the API and the deploy endpoints |
| `toon.<domain>` | the published content and the content login |

These come from a dotted `domain-format` plus `root-component`.
`deploy/toon-project.example.yaml` sets them in the deployment's
`publish-on-web` config:

```yaml
deployments:
  - name: productie
    services:
      - reference: publish-on-web
        config:
          domain-format: component.subdomain
          subdomain: toon
          base-domain: rijks.app
          issuer: letsencrypt
          root-component: beheer
```

`component.subdomain` yields `{component}.{subdomain}.{domain}`; because the
component is called `beheer` that is `beheer.toon.rijks.app`.
`root-component` makes that same component also serve the address without that
first label: `toon.rijks.app`. Two Ingress objects, two Let's Encrypt
certificates, one pod.

Three things to know:

- **The platform keeps the web address fields under the `publish-on-web`
  service, per deployment.** `zadctl service config get publish-on-web` shows
  them for `productie`: `issuer`, `subdomain`, `base-domain`, `domain-format`
  and `root-component`. A file from before schema 2.7 can still have them
  loose on the deployment: the platform reads that form and moves the fields
  under the service when it migrates the file. The deployment entry has to be
  a record with `reference`, because a deployment refuses the single-key form
  (`- publish-on-web:`) that a project entry may still use. There is
  no `domain-mode` any more: the platform's v2.8 migration turned `nice-url`
  into `domain-format: component.subdomain` and dropped the key. A subdomain
  is registered for a dotted `domain-format` with a component in it, plus
  `subdomain` and `base-domain`. The root address (`toon.rijks.app`) also
  needs `root-component` and the approval below (see
  `opi/manager/project_manager.py` in `RijksICTGilde/RIG-Cluster`).
- **The component name is the first label of the hostname.** That is why the
  component is called `beheer` and not `app`.
- **Approval is a hard precondition.** All platform domains (`rijks.app`,
  `rijksapps.nl`, `rijksapp.nl`, `rijksapp.dev`) have restricted subdomains.
  Both the domain and the subdomain have to be `approved` in the `domains`
  block, which sits in the config of the project's `publish-on-web` service.
  If it says `requested`, the deployment falls back
  **silently** to `component-deployment-project` on the cluster address. There
  is no error message: the app runs, but on a different host than
  `TOON_BASE_URL` and `TOON_CONTENT_BASE_URL` say, and then the host
  separation refuses everything.

Request the subdomain through the portal or the API; a platform administrator
sets it to `approved`. Check with `zadctl project subdomains` and
`zadctl project check-subdomain toon rijks.app`: that second command wants
subdomain and base domain, both mandatory.

## 4. Applying the configuration

Take `deploy/toon-project.example.yaml` as a base and adjust: `name`, `users`,
`subdomain`, `base-domain` and the redirect URI in the Keycloak service
configuration. The file validates against schema 2.17 of RIG-Cluster
(`operations-manager/python/opi/schemas/project_v2.json` at `2d27357`) and
names that version in `schema-version`, because the platform checks a file
against the schema of the version it names.

What is in it and why:

| Part | Why |
|---|---|
| `services: publish-on-web, postgresql-database, persistent-storage, keycloak` | the four services Toon needs |
| component `beheer`, inbound 8080 | the app; one container, port 8080 as in the Containerfile |
| `persistent-storage` `content` on `/content` | the content volume, `TOON_CONTENT_ROOT` |
| `probe: scheme: tcp` | `/-/healthz` exists on the admin host only and the probe arrives with the pod IP as Host; an HTTP probe would always fail |
| `aliases` for `TOON_DB_URL` | the DB service delivers separate variables, Toon wants a DSN |
| `backup: enabled: true` | content sits on a PVC, not in the database |

Changes go in through the portal, `zadctl` or the API; the project file itself
is managed by the platform. Useful commands:

```bash
zadctl project describe
zadctl project pending        # saved but not deployed yet
zadctl project status         # deployments, components and URLs
```

## 5. Setting secrets and settings

Two layers. Non-secret settings sit as `env-vars` in the project file; secrets
go in as **user-env-vars**, stored AGE-encrypted in the project file and
delivered as a Secret through `envFrom` in the pod:

```bash
zadctl env add -c beheer --deployment productie \
  TOON_SESSION_SECRET=... \
  TOON_AUDIT_PEPPER=... \
  TOON_AUDIT_IP_KEY=...
```

`zadctl env` writes user-env-vars, and those have two levels of their own.
Without `--deployment` they land component-wide
(`components[].user-env-vars`, in the root of the project) and apply to every
deployment; with `--deployment` they sit under that one deployment and win
over the component-wide value. That choice determines what a second
deployment inherits, because a clone does not copy the deployment block of
the component along with it (§8, "A second deployment").

The settings are `TOON_<NAME>` variables. The old `PLAK_<NAME>` names are not
read: a deployment that has only those stops at its entrypoint with `database
unreachable after 30 attempts`, whatever the database is doing.

What Toon needs. `TOON_DB_URL`, `TOON_CONTENT_ROOT`, `TOON_SESSION_SECRET`,
`TOON_AUDIT_PEPPER` and `TOON_AUDIT_IP_KEY` have no default value and are
always there; the bottom four become mandatory as soon as
`TOON_ENVIRONMENT=productie`. If one is missing the app does not start and the
error message names the variable. `TOON_BOOTSTRAP_ADMIN_SUB` may technically
stay empty, but then nobody is a platform administrator: every first visit
immediately becomes an active but ordinary member, and there is nobody to make
anybody an administrator.

| Variable | Source | Notes |
|---|---|---|
| `TOON_DB_URL` | alias on the DB service | `postgresql+asyncpg://...`; the app, alembic and the purge job all three use this one account |
| `TOON_CONTENT_ROOT` | env-vars | equal to the `mount-path` of the volume: `/content` |
| `TOON_SESSION_SECRET` | user-env-var | at least 32 bytes. Replacing it signs everyone out (`docs/security.md`, "Signing everyone out") |
| `TOON_AUDIT_PEPPER` | user-env-var | at least 32 bytes (`openssl rand -hex 32`), different from `TOON_SESSION_SECRET` and from every previous pepper. See below for rotating |
| `TOON_AUDIT_PEPPER_PREVIOUS` | user-env-var | optional, only after a rotation: the peppers `TOON_AUDIT_PEPPER` replaced, comma-separated, newest first. Each at least 32 bytes and different from `TOON_AUDIT_PEPPER`, `TOON_SESSION_SECRET`, the IP keys and the other entries. See below |
| `TOON_AUDIT_IP_KEY` | user-env-var | base64 of 32 random bytes (`openssl rand -base64 32`), different from `TOON_SESSION_SECRET`, the peppers and every key in `TOON_AUDIT_IP_KEY_PREVIOUS`. See below for rotating |
| `TOON_AUDIT_IP_KEY_PREVIOUS` | user-env-var | optional, only after a rotation: the keys `TOON_AUDIT_IP_KEY` replaced, comma-separated, newest first, each in the format of the key itself. A single key works. See below |
| `TOON_BOOTSTRAP_ADMIN_SUB` | env-vars | the `sub` of the first platform administrator, otherwise nobody can get in |
| `TOON_ENVIRONMENT` | env-vars | `productie` |
| `TOON_BASE_URL` | env-vars | `https://beheer.toon.<domain>` |
| `TOON_CONTENT_BASE_URL` | env-vars | `https://toon.<domain>` |
| `TOON_BEHIND_PROXY` | env-vars | `true`: the HAProxy router stands in front of the pod |
| `TOON_OIDC_ISS_REQUIRED` | env-vars | `true` |
| `TOON_IDP_RECHECK_SECONDS` | env-vars | optional, default `900`; how often at most a session is checked again at Keycloak, `0` turns it off |
| `TOON_OIDC_RP_LOGOUT` | env-vars | `false` until `{TOON_CONTENT_BASE_URL}/-/logout?from=beheer` is registered as post-logout redirect at the IdP |
| `TOON_AUDIT_LOOKUP_DAILY_LIMIT` | env-vars | optional, default 25, 1-1000; daily limit per platform administrator on resolving a pseudonym or IP address |
| `TOON_CI_FORGEJO_HOSTS` | env-vars | optional, comma-separated list of https base URLs, default `https://code.overheid.nl`; every Forgejo instance whose OIDC ID token from Actions is accepted for CI publishing |
| `TOON_OPERATOR_NAME` | env-vars | optional, empty by default: the organisation that runs this installation, as people should read it (`Digi Gilde`). The public privacy and accessibility pages and `GET /-/api/v1/operator` show it |
| `TOON_OPERATOR_EMAIL` | env-vars | optional, empty by default: where people reach that organisation about privacy, accessibility and questions (`digigilde@rijksoverheid.nl`). It is also the mail `Contact` in `security.txt`, after the GitHub advisory form, so security reports about this installation reach the operator. A plain address without a display name, or the app does not start |
| `TOON_SECURITY_TXT_NCSC` | env-vars | optional, default `false`. `true` lists the CVD routes of NCSC-NL in `security.txt`, the central reporting point for the Dutch central government. The Digi Gilde's installation sets `true`. Leave it off for an installation outside the central government |
| `TOON_FEEDBACK_SCREENSHOT_MAX_BYTES` | env-vars | optional, bytes, default `2097152` (2 MiB), from 1 to `16777216` (16 MiB). The largest screenshot sent with feedback. The widget makes none larger than this, nor larger than 2 MiB. It sets how much memory feedback uploads take (below) |
| `TOON_FEEDBACK_RESOLVED_RETENTION_DAYS` | env-vars | optional, default `90`, from 0 to 3650, `0` keeps. The nightly cleanup deletes a resolved feedback item this many days after it was resolved |
| `TOON_FEEDBACK_SCREENSHOT_RETENTION_DAYS` | env-vars | optional, default `30`, from 0 to 3650, `0` keeps. The same for the screenshot of a resolved item |
| `TOON_FEEDBACK_OPEN_RETENTION_DAYS` | env-vars | optional, default `365`, from 0 to 3650, `0` keeps. The same for an item still new or seen, counted from when it came in |
| `TOON_SMTP_HOST` | alias on the `send-email` service | optional, empty by default, which means no email: the email choices are not offered and nothing is sent. Toon reads the `SMTP_*` variables itself when this is empty, so nothing needs mapping, and none of them when it is set (§6b) |
| `TOON_SMTP_PORT` | alias on the `send-email` service | optional, default `587`. Without `TOON_SMTP_HOST` it falls back to `SMTP_PORT` |
| `TOON_SMTP_USERNAME`, `TOON_SMTP_PASSWORD` | alias on the `send-email` service | optional. Without `TOON_SMTP_HOST` they fall back, as a pair, to `SMTP_USERNAME` and `SMTP_PASSWORD`. Both or neither; the password is never logged |
| `TOON_SMTP_FROM` | alias on the `send-email` service | Required with `TOON_SMTP_HOST`, otherwise it falls back to `SMTP_FROM`. The relay rewrites the sender anyway (§6b) |
| `TOON_SMTP_TLS` | env-vars | optional, `starttls` (the default) or `none`. ZAD's relay needs `none` today (§6b) |
| `TOON_FEEDBACK_EMAIL_DAILY_MAX` | env-vars | optional, default `950`, from 1 to 100000. Notification emails per UTC day, counted in the database across every replica. One site gets at most 250 of them, or a third of this setting where that is less. Keep it under the `messages-per-day` of ZAD's `send-email` service, 1000 by default (§6b) |
| `TOON_FEEDBACK_EMAIL_WINDOW_MINUTES` | env-vars | optional, default `10`, from 0 to 1440. How long the oldest waiting item of a site waits for others before one email carries them all; `0` sends an email per item |
| `TOON_FEEDBACK_MATTERMOST_WINDOW_MINUTES` | env-vars | optional, default `10`, from 0 to 1440. The same for Mattermost, where `0` is one post per item |
| `TOON_FEEDBACK_WEBHOOK_HOSTS` | env-vars | optional, empty by default, which turns Mattermost off. The hosts a Mattermost incoming webhook may point at, comma-separated, each `host` (port 443) or `host:port`, with the path of the Mattermost server if it has one (`example.org/chat`), never an IP address (§6b) |
| `TOON_RATELIMIT_FEEDBACK_MAX` | env-vars | optional, default `300`, at least 1. Requests per window per client to anything under `/-/feedback/` on the content host |
| `TOON_RATELIMIT_FEEDBACK_WINDOW_S` | env-vars | optional, seconds, default `60`, at least 1. The window of that limit |
| `TOON_RATELIMIT_FEEDBACK_GLOBAL_MAX` | env-vars | optional, default `10000`, at least 1. Those requests of every client together, per window |
| `TOON_INGEST_MAX_BODY` | env-vars | optional, bytes, default `104857600` (100 MiB); the largest upload |
| `TOON_INGEST_MAX_FILE` | env-vars | optional, bytes, default `52428800` (50 MiB); the largest single unpacked file |
| `TOON_INGEST_MAX_TOTAL` | env-vars | optional, bytes, default `209715200` (200 MiB); the largest unpacked site per deploy |
| `TOON_SITE_MAX_BYTES` | env-vars | optional, bytes, default `524288000` (500 MiB), `0` turns it off; what all versions of one site together may occupy. ZAD runs with the default: the 10Gi volume leaves room for some nineteen sites at their maximum (§9) |
| `TOON_LIVE_VERSIONS_KEPT` | env-vars | optional, default `5`, `0` keeps everything; previous live versions the nightly cleanup keeps besides the current live one, for every site without a number of its own |
| `TOON_STORAGE_MIN_FREE_BYTES` | env-vars | optional, bytes, default `104857600` (100 MiB), `0` turns it off; free space a deploy never takes the volume below |

The last six defaults fit the 10Gi content volume (§9). While a deploy runs,
its upload and what it unpacks sit on the volume side by side, so one deploy
needs at most `TOON_INGEST_MAX_BODY` plus `TOON_INGEST_MAX_TOTAL` (300 MiB)
on top of the stored versions. Toon measures the actual deploy, not that
maximum: it checks the declared upload size before reading the body and keeps
checking while it writes, refusing with `503` `STORAGE_UNAVAILABLE` rather than
letting the volume drop below `TOON_STORAGE_MIN_FREE_BYTES`. Keep the floor plus
one full-size deploy (400 MiB with the defaults) well below the volume size, or
a large deploy can only ever be refused.

Site feedback keeps its screenshots in PostgreSQL, not on the content volume
(TDR-0013): at most 500 MiB for the whole platform and 50 MiB per site. Count
those 500 MiB, with the text of the items and replies, towards the database.
Once the platform-wide cap is reached, a WARNING that starts with
`The platform-wide cap on feedback screenshots is reached` appears at most
once every ten minutes per process, and every site refuses a screenshot that
does not fit until items are deleted or screenshots pass their retention.
Alert as well on a WARNING that starts with `Refused feedback page tokens:`.
Each process writes it once for a window of ten minutes in which the
feedback widget API and the route that hides the button refused more than
100 page tokens, with the total and the count per reason (`unopened`,
`expired`, `session`, `consent`, `gate`, `feedback_off`, `site`). Many
`unopened` or `site` point at somebody trying tokens, unless
`TOON_SESSION_SECRET` was just rotated: then every page still open from
before sends a token that no longer opens. `session` comes from pages left
open after their visitor signed out, and `expired` from pages left open past
twelve hours (design.md §16.5). The line holds no
address, account, site or token.
In the pod's memory, feedback uploads in flight take at most 32 times
`TOON_FEEDBACK_SCREENSHOT_MAX_BYTES` plus 64 KiB, plus about an eighth, plus
two copies of one screenshot (design.md §16.10): about 78 MiB at the default.
Keep that well under the memory of the pod. The widget and its
editor ship in the image (`/app/spa/feedback-widget.js` and
`/app/spa/feedback-editor.js`, read at startup) and need no setting. The
widget does need `TOON_BASE_URL`, for its link to the privacy statement,
which production sets anyway.

Besides the host separation, `TOON_BASE_URL` is also the exact CI audience: a
GitHub or Forgejo workflow requests its ID token with this value as
`audience`, and Toon refuses a token whose `aud` is not literally equal to it
(`ci/tokens.py`, no normalisation of a trailing `/`). Without
`TOON_BASE_URL` CI tokens are refused anyway. The pod needs outbound https to
`token.actions.githubusercontent.com` (JWKS for GitHub tokens),
`api.github.com` (looking up repositories when linking) and every host in
`TOON_CI_FORGEJO_HOSTS` (JWKS and repository lookup for Forgejo); without
those outbound connections linking does not work and CI deploys are refused
with `CI_PROVIDER_UNREACHABLE`.

Rotating `TOON_AUDIT_PEPPER` or `TOON_AUDIT_IP_KEY`: put the current value at
the front of `TOON_AUDIT_PEPPER_PREVIOUS` or `TOON_AUDIT_IP_KEY_PREVIOUS`, set
the new value as the current one, and deploy. New audit records use the new
value. Older ones stay traceable (pseudonyms) and revealable (IP addresses) as
long as the value they were written under is in its list. Only remove an entry
once every row written under it is purged, at most 1096 days after the
rotation, provided the purge runs. After that those records can no longer be
traced or revealed (`docs/security.md`), although they do stay in place until
their own retention period is up.

On ZAD, `zadctl env set` changes a variable that exists and `zadctl env add`
creates a list the first time. Both go to the deployment layer, like the
secrets themselves, and each call rolls out at once unless you pass
`--no-rollout`. Pass it to both calls and roll the two out together with
`zadctl deployment refresh productie`. Rolled out one at a time, the order
bites either way. The list first fails, because the app refuses to start when
a previous value equals the current one. The new value first leaves the older
rows out of reach until the list follows.
The steps, the check on the startup log, what rotation does not repair and
what removing an entry too early costs are in `docs/audit-log.md` ("Rotating
the pepper and the IP key").

`TOON_BASE_URL` and `TOON_CONTENT_BASE_URL` are not cosmetic. The app derives
the host separation from them (which path exists on which host), the HSTS
decision, and every shareable URL the SPA shows. If they differ from what the
ingress serves, everybody gets a neutral 404.

### OIDC

The `keycloak` service injects `OIDC_DISCOVERY_URL`, `OIDC_CLIENT_ID` and
`OIDC_CLIENT_SECRET` (without the `TOON_` prefix). Toon reads those as the
source for `TOON_OIDC_ISSUER`, `TOON_OIDC_CLIENT_ID` and
`TOON_OIDC_CLIENT_SECRET`, so you do not have to set those three yourself.
What you do have to set:

- `TOON_OIDC_CLIENT_AUTH=client_secret_post`. The ZAD Keycloak creates a
  client-secret client; `private_key_jwt` cannot be set through self-service
  (see §10).
- `TOON_OIDC_REQUIRED_ACR=` (empty). The ZAD Keycloak advertises only the acr
  values `0` and `1`, so an eIDAS LoA requirement shuts everybody out. At
  startup the app logs explicitly that there is no acr check.

### Revalidation at the IdP

With `TOON_IDP_RECHECK_SECONDS` (default 900) Toon redeems the refresh token
of the session at the token endpoint of Keycloak on the first request after
that interval, with the same client authentication as the login
(`TOON_OIDC_CLIENT_AUTH`). If Keycloak refuses with `invalid_grant`, the
session has been ended there (blocked, deleted, logged out) and the Toon
session lapses immediately. For that the pod needs outbound https to the
Keycloak service, which already applied for the login anyway.

If something goes wrong with the link itself instead of with a session
(`invalid_client` because the client secret no longer matches,
`unauthorized_client` or `unsupported_grant_type` because the client is not
allowed the refresh grant), then nobody is logged out, but Toon complains
loudly: an ERROR line with the error code and the issuer, at most one per
minute, and for as long as it lasts `GET /-/healthz` on the admin host
answers with status 200 and

```json
{"status": "degraded", "checks": ["idp_revalidation"]}
```

The endpoint is public, so it names only the check, never the error code; the
ERROR line in the log is where that is. The probe on ZAD is `tcp`, so it does
not notice either: alarm on the log or on `/-/healthz`. The first successful
revalidation clears the complaint by itself.

The precondition is that the client issues a refresh token; with the default
`sso-only` template of the ZAD Keycloak it does. If the client issues none,
the session stays and the app logs a warning per session: the revalidation is
then no extra risk, but also no extra certainty.

### Content volume

Nobody watches the ZAD probe (`tcp`), so trouble with the content volume (10Gi,
§9) is made visible in three places.

`GET https://beheer.toon.<domain>/-/healthz` is public and needs no login. It
is on the admin host only; the content host answers it with the neutral 404.
It is never cached, and it counts against the normal rate limit. The answer
names only the checks that complain, never a message or a number:

| Answer | Status | Meaning |
|---|---|---|
| `{"status": "ok"}` | 200 | nothing complains |
| `{"status": "degraded", "checks": ["storage"]}` | 200 | one or more of `storage`, `content_root`, `idp_revalidation` complain |
| `{"status": "fail", "checks": ["database"]}` | 503 | the database does not answer within two seconds (`SELECT 1`); degraded checks may be listed next to `database` |

`storage` appears as soon as the free space drops below
`TOON_STORAGE_MIN_FREE_BYTES` plus `TOON_INGEST_MAX_TOTAL` (300 MiB with the
defaults): the point where a deploy of the maximum size would be refused. With
`TOON_STORAGE_MIN_FREE_BYTES=0` the check is off and the check never appears.

`content_root` is decided once, at startup, and only with
`TOON_ENVIRONMENT=productie`: the content root is on the same device as its
parent, so no volume is mounted there. Toon creates the directory itself, so a
wrong `TOON_CONTENT_ROOT` would otherwise write into the container's own layer
and lose everything at the next restart. This is a warning, the pod starts
anyway, and only a restart with the right mount clears it.

Several complaints sit in one answer, in the order `database`, `storage`,
`content_root`, `idp_revalidation`. The detailed messages are in the log and on
"Platformbeheer".

The log is the place to alarm on, because it is there without anyone calling
anything. The low-space condition is measured every five minutes by a small
task inside the app, and writes an ERROR line (`Content volume has 240 MiB
free; a deploy of the maximum size (200 MiB) would take it below the 100 MiB
reserve. Deploys will be refused soon; free up space or enlarge the volume.`)
at most once per hour for as long as it lasts. A content root that is not a
mount point writes an ERROR line once, at startup.

The nightly cleanup also reclaims directories that lost their row (a pod
stopped between writing a version and recording it, or between deleting the
row and the files). It moves them into `/content/_reclaimed/`, named
`<moment>-<site_id>_<version_id>` or `<moment>-<site_id>`, and removes them
from there after 7 days; until then `mv` puts one back. A WARNING line names
what moved. When the database and the volume disagree too much, it moves
nothing and writes an ERROR line instead (`Left ... directories without a
row in place, the database and the content volume disagree: ...`): a site
whose version rows match none of its directories, or more versions without a
row than with one. That is the line to alarm on after restoring a database
backup or changing `TOON_DB_URL`.

A platform administrator sees the whole volume in the admin SPA, on
"Platformbeheer" (`/-/platform`), below the member list: size, used and
free, without any group or site. It is backed by
`GET /-/api/v1/platform/storage` (platform administrators only) and turns red
under the same threshold as `storage`.

## 6. Registering the second OIDC redirect URI

Toon logs in on two origins: `/-/oauth2/callback` on the admin host and
`/-/oauth2/callback` on the content host. The ZAD Keycloak automatically sets
`https://{host}/*` for every **ingress host of the deployment**, but as soon
as `domain-format` is set explicitly the root host is not counted in there.
So the content callback has to be added by hand, in the Keycloak service
configuration of the project:

```yaml
services:
  - keycloak:
      config:
        template: sso-only
        additional_redirect_uris:
          - "https://toon.rijks.app/-/oauth2/callback"
```

One line of its own per environment. After the first rollout, check that both
URIs are on the client; without the second one every viewer login breaks on
`invalid_redirect_uri`.

## 6a. Keycloak client: logout settings

Toon offers the endpoint from OIDC Back-Channel Logout 1.0 on the admin host:

```
POST https://beheer.toon.<domain>/-/oidc/backchannel-logout
```

The endpoint expects a `logout_token` as a form field. A cheap, unverified
pre-check runs first (token size, JWT shape, `typ`/`alg`, `iss`, a recent
`iat`, `jti`, no `nonce`, the `events` claim, and a jti already in the replay
cache), then the full check: the signature (through the JWKS of the issuer),
`iss`, `aud`, a recent `iat`, `exp`, the claim `events` with
`http://schemas.openid.net/event/backchannel-logout`, the presence of `sid` or
`sub`, the absence of a `nonce`, and a `jti` that did not come by shortly
before. After that the corresponding Toon sessions (admin and content) lapse
and a 200 follows with `Cache-Control: no-store`. See `docs/security.md`
("Session lifetime and logout") for the full session picture and the
pre-check.

Self-service has no field for this, so this is set per client in the Keycloak
admin console (Clients -> `<client>` -> Settings), where the project has
access; otherwise ask the platform team.

The Keycloak service does have a field `Logout-pad` (`logout-path` in the
project file), but that sets the front-channel logout URL of the client, which
Keycloak only uses while Front channel logout is on. Leave it empty for Toon:
the endpoint above is back-channel, and Toon ends its own session before it
redirects (to Keycloak's end-session endpoint if `TOON_OIDC_RP_LOGOUT` is on).

Per environment, on the client in the ZAD Keycloak (Clients -> `<client>` ->
Settings):

| Field | Value | Why |
|---|---|---|
| Front channel logout | Off | While it is on, Keycloak skips back-channel logout for the client entirely, whatever the URL says |
| Backchannel logout URL | `https://beheer.toon.<domain>/-/oidc/backchannel-logout` | Empty means Keycloak never calls us and `POST /-/oidc/backchannel-logout` is dead code. Per environment its own admin host |
| Backchannel logout session required | On | Puts `sid` in the logout token, which is what matches the exact session; only the session it is about lapses. Off means the token carries only a `sub`, and every session of that person lapses |
| Backchannel logout revoke offline sessions | Off | Only adds a `revoke_offline_access` event to the token; Toon keeps no offline sessions and does not act on it |
| Admin URL | empty | With no back-channel URL, Keycloak would fall back to this one in its own pre-OIDC format, which Toon does not speak |

On a client that exists, a rollout leaves these settings alone. The update
that `create_deployment_client` sends covers only the redirect URIs, the web
origins and the attributes `post.logout.redirect.uris` and
`frontchannel.logout.url`, merged over the attributes that are there
(`opi/connectors/keycloak.py` in `RijksICTGilde/RIG-Cluster`, read in `main`
on 3 November 2026 and not measured). A new or recreated client starts
without any of this and with Front channel logout on, so the table applies
to it again.

Without this configuration the rest works fine: the endpoint then only exists
and is never called, and the periodic revalidation stays the boundary (at
most `TOON_IDP_RECHECK_SECONDS`, see `docs/security.md`).

Test it: log in, sign the session out from Users -> Sessions in the Keycloak
console, and refresh. You should land on the login page at once rather than
after the session's 12-hour cap; the attempt shows up as an `idp_session_ended`
audit event with reason `IDP_BACKCHANNEL_LOGOUT` (`audit/vocabulary.py`).

## 6b. Notifications of new feedback

Toon tells people of new feedback by email and in a Mattermost channel
(`docs/design.md` §16.16, TDR-0023). Both are optional and off until the
steps below are done: without them Toon runs as before.

**Email goes through ZAD's `send-email` service.** Enabling it is a request:
it shows on `/admin/approvals` and a ZAD administrator approves it. Until then
there is no SMTP account, no network policy and no `SMTP_*` variable, so
`TOON_SMTP_HOST` stays empty and Toon simply has no email: the email choices
are not offered and nothing is sent. Request it in two places, in the project
file:

```yaml
services:
  - name: send-email
    config:
      from-name: Toon
```

and on the component `beheer`, by adding `send-email` to its `services`, as
for the other services. `from-name` is what recipients see: the relay rewrites
the whole `From:` header from it, address and name, so Toon's own sender is
replaced. ZAD lets each deployment send 1000 messages a day. A higher
`messages-per-day` in the same `config` is a request of its own, which a ZAD
administrator approves.

Once approved, the component gets `SMTP_HOST`, `SMTP_PORT` (587),
`SMTP_USERNAME`, `SMTP_PASSWORD` and `SMTP_FROM`, each with an `APP_` alias,
and the service adds the egress network policy to the relay on 587 itself.
Toon reads those `SMTP_*` variables itself, so nothing needs mapping. They
describe one relay and its account, so Toon ignores them all when
`TOON_SMTP_HOST` names another server.

**`TOON_SMTP_TLS=none`, for now.** The relay offers STARTTLS with a
self-signed certificate, which nobody can verify, and ZAD tells applications
to connect without TLS
([RIG-Cluster#439](https://github.com/RijksICTGilde/RIG-Cluster/issues/439)).
The login and the message then cross the cluster in the clear. Toon's default,
`starttls`, refuses a certificate it cannot verify, so on ZAD set `TOON_SMTP_TLS=none` in `env-vars`. In production Toon then logs a
WARNING at startup that starts with `TOON_SMTP_TLS=none`. Switch back to
`starttls` as soon as the relay has a certificate Toon can verify (TDR-0023,
"Revisit when").

**The daily cap.** `TOON_FEEDBACK_EMAIL_DAILY_MAX` (default 950) is Toon's
own ceiling, counted in the database. Keep it under ZAD's `messages-per-day`:
over that the relay turns messages away, and Toon gives up on an email after
five attempts. At Toon's own cap no email is lost: every waiting email moves
to the next day, one WARNING says so, and Mattermost goes on.

**The windows.** `TOON_FEEDBACK_EMAIL_WINDOW_MINUTES` (default 10) batches
email per site, so a burst is one message per member per window.
`TOON_FEEDBACK_MATTERMOST_WINDOW_MINUTES` (default 10) does the same for the
posts in a channel.

**Mattermost.** Toon posts only to a host the operator lists in
`TOON_FEEDBACK_WEBHOOK_HOSTS`: the host of the organisation's Mattermost, as
`host` for port 443 or `host:port`. A Mattermost at
`https://example.org/chat` is `example.org/chat`: then only webhooks of that
server are allowed, and nothing else on the host gets a post. Leave out
`/hooks`. List only hosts you trust: Toon trusts DNS for them. The tenant
baseline network policy lets a pod out on 443 and 80 only, so a webhook on
another port does not get out on ZAD without a change to that policy. An
empty list turns Mattermost off, and the admin interface does not offer it.
A post holds the page and a link to the feedback, never the comment.

**`TOON_BASE_URL`** must be set, for the links in the messages. Production
sets it anyway.

Turning it on:

1. Add `send-email` to the project file (with `from-name`) and to the component `beheer`, and have a ZAD
   administrator approve the request.
2. Set `TOON_SMTP_TLS=none` in `env-vars`.
3. For Mattermost, set `TOON_FEEDBACK_WEBHOOK_HOSTS` to the Mattermost host
   (port 443), with its path if it has one.
4. Roll out with `zadctl deployment refresh productie` and check the startup
   log for the `TOON_SMTP_TLS=none` warning.
5. As a member, open the profile page and choose email, then give feedback on
   a preview and see the message arrive.

## 7. Running migrations

**ZAD has no notion of a Job.** The project schema has no place for a one-off
task, and `zadctl` has no `job` command. There are three real routes:

1. **Ad-hoc job in the portal** (the designated route for a one-off
   migration). Under Acties of a deployment there is "job run": image plus
   command, executed as one pod with the database variables of that
   deployment. Run `alembic upgrade head` there with the same image as the
   app. Only in the web UI: not in `zadctl`, not in the v2 API, so not from
   CI.
2. **Migrating at container start.** Have the start command do
   `alembic upgrade head` first and then uvicorn. That can be done with
   `command:` on the component, or by putting it in the image. Safe because
   ZAD fixes the number of replicas hard at 1 and switches automatically to
   `Recreate` with a persistent volume: two migrations never run at the same
   time. Price: a failed migration is a pod that does not start, and the
   rollout only notices that through the probe.
3. **Bootstrap actions**: HTTP calls that the platform fires at the app after
   the rollout. That is suitable for initialisation through an endpoint, not
   for a schema migration, and the field is not in the schema version that
   `deploy/toon-project.example.yaml` is validated against.

Route 1 is the most honest for the first rollout (you see the output), route 2
is the route as soon as there are regular migrations. Pick one and write it
down. A migration that moves version directories (`0003_storage_by_site_id`)
needs the content volume and `TOON_CONTENT_ROOT`, which only the app's own pod
has: it refuses to run without them, so take route 2 for it. Should it stop
halfway, let the pod start again rather than rolling back. Once `0003` has
run there is no previous image to roll back to: the entrypoint runs
`alembic upgrade head` under `set -eu`, an image without `0003` fails on the
revision it does not know, and the pod crash-loops. The only way back is the
pair of backups, volume and database, restored together. So right before the
rollout that carries this migration, start a manual backup of both on ZAD
(`backup: enabled: true`, §4), and check the free space on "Platformbeheer"
first: a full volume, or a directory already at a version's new place, stops
the migration, and with `Recreate` that is every site down until someone
intervenes.
`0004_site_id_required` refuses to go down once a repository link requires
the site id, since upgrading again would let every link publish without one.
An image without `0004` does not start on a database that has it either, but
here there is a way back: `alembic stamp 0003_storage_by_site_id` from the
current image (route 1 is enough, it needs no volume) marks the database as
before `0004` and leaves the column in place, which the older code ignores.
The rename to Toon adds no migration, so going back over it needs no stamp. A
CLI session signed in on one side of it does not work on the other, because a
stored hash covers the token prefix.

An image from before compression (design.md §5.4a) cannot serve a file that a
newer one keeps compressed only: it answers 404. The current image has no way
to put those files back, and it ignores a leftover `TOON_STORE_COMPRESSED`.
To roll back past compression, go back to `v2026.11.11` first and follow the
steps in its own copy of this section.

An image from before the `TOON_` names, so older than `v2026.11.2`, reads only
the `PLAK_` variables, and without them its entrypoint stops with `database
unreachable after 30 attempts`. Put them back before you switch to such an
image. It also cannot read what newer images wrote. An IP address encrypted
under version `0x03` cannot be revealed (404 `AUDIT_IP_UNKNOWN`), and
`--against` refuses a chain head in the `toon-audit-chain-checkpoint/3` format.
Both work again after rolling forward, and nothing is lost.

Toon runs on one database account. The shared PostgreSQL service delivers one
user plus an `_ro` variant, and no `CREATE ROLE`. The app, alembic and the
purge job therefore all three use `TOON_DB_URL`. Local runs the same way, so
that dev and production give the same picture.

The retention period of the audit log stays in place, because the triggers
from `0001_base` enforce it (`docs/audit-log.md`). What is missing is the layer
underneath: that one account is also the owner of the table and can turn off
the triggers, rewrite the functions or `TRUNCATE` the table.

Without a notion of a Job there is no scheduled task either, so the app purges
by itself: every night at 04:00 UTC it publishes the chain head and then
deletes what has outlived its retention (`audit/retention_job.py`). A night
that fails logs an ERROR and leaves the rows for the next one.
`python -m toon.audit.retention` purges by hand.

Whoever wants the separation back needs the separate service
`namespace-postgresql-database`: that one does offer `CREATEROLE` and
`postInitSQL`, the place to put the roles and their rights. That is heavier
and worth a conversation with the platform team; the audit log is the
strongest argument for having that conversation.

## 8. Linking CI

`.github/workflows/ci.yml` runs lint, backend tests, typecheck, build,
frontend tests and the CSP check on the built SPA.
`.github/workflows/deploy.yml` builds the image, pushes it to GHCR and deploys
with `RijksICTGilde/zad-actions`. Both are pinned to commit SHAs.

Production follows release tags only. A push to `beta` builds, scans and
attests its image, and rolls out to the deployment `beta` in the preview
project and nowhere else ("The deployment `beta`" below). A tag
`vYYYY.M.D` (or `vYYYY.M.D.N` for a second release that day) rolls out to
`productie`. Its image has one tag, `YYYY.M.D`, and that version baked in as
`TOON_VERSION`. Production gets it by digest, the one this run built and
scanned, after checking that `deploy.yml` attested it for this release tag.
ZAD therefore shows the digest, and the GitHub Release says which version that
is. The release workflow sets the tag (`docs/releasing.md`); the tag rulesets
let nobody else.

Before rolling out, the `production` job refuses the tag, and goes red, when it
does not match `vYYYY.M.D[.N]` (no leading zeros), when the tagged commit is not
on `beta` or has no section in `CHANGELOG.md`, or when it is not the newest
release tag, so pushing an old tag again never rolls production back.

After the rollout the job wants `{"status": "ok"}` from
`https://beheer.toon.rijks.app/-/healthz` and Toon's neutral 404 from
`https://toon.rijks.app/-/healthz`. ZAD's own verdict is not enough: its task
also succeeds when the app was synced and does not run, and then leaves only a
warning. The check also catches a `TOON_BASE_URL` or `TOON_CONTENT_BASE_URL`
that differs from the addresses ZAD serves. What to do when it fails is in
`docs/releasing.md` ("When production fails its check"). Whoever moves
production to another address changes it in `deploy.yml` too.

A pull request builds, scans and attests its image and stops there, unless a
maintainer gives it the label `preview`: then it gets a preview of its own, in
a ZAD project that holds no production ("Pull request previews" below,
TDR-0012). Reviewing without one happens on the dev stack
(`docs/local-development.md`), which serves both origins on `localhost:8080`.

The first previews, in the production project, were tried and taken out again
on 3 October 2026. Not because another
deployment cannot have two origins -- it can, exactly as `productie` does --
but because each one needs a subdomain of its own, and every new subdomain
costs an approval:

- Two hostnames need a dotted domain (`rijks.app`, `rijksapp.nl`,
  `rijksapp.dev`). The cluster's own domain needs no claim at all, but is
  `supports-dots: false`, and that flag is about the certificate: the cluster
  serves `DNS:*.rig.prd1.gn2.quattro.rijksapps.nl`, a wildcard that covers one
  label. A dotted format there is accepted, rolls out, reports `Healthy` and
  then serves a certificate for a name it does not carry:
  `beheer.proef.plak-jr3.rig.prd1...` gives `SSL: no alternative certificate
  subject name matches target host name`. On the hyphenated formats, which do
  fit the wildcard, `root-component` makes no second ingress: measured with
  `component-deployment-project` plus `root-component: beheer`, the API
  returns one URL.
- A dotted domain needs a subdomain claim, and a subdomain belongs to exactly
  one deployment. When this was tried, `productie` held `plak | rijks.app`,
  and a second deployment asking for it failed the rollout with "Subdomein
  'plak.rijks.app' is niet beschikbaar".
- A subdomain of its own per pull request does work, and was measured to
  compose the right addresses, but every claim arrives as `requested` and
  waits for a platform administrator. One approval for one long-lived
  deployment is nothing; one per pull request is not a thing to build on.

And a clone carries no deployment-level variables at all, only the
component-wide ones, so `TOON_CONTENT_BASE_URL` and `TOON_BASE_URL` were
missing and the pod refused to start:
`ConfigurationError: TOON_CONTENT_BASE_URL: Field required`.

One thing to know when judging this yourself: a sleeping preview reports
`Healthy`, and its address can answer 200. That is `zad-waker`, the sleep-mode
page the platform puts in front of a deployment scaled to zero, not the
application. Without a waker the address answers 503, "Applicatie niet
gevonden".

So what was blocked is the environment *per pull request* on a claimed
subdomain, not the environment. A deployment that lives on, with one subdomain
approved once, works exactly as `productie` does. The previews below avoid the
claim altogether: they live on the cluster wildcard, with a second component
for the content host.

### A second deployment

Beside `productie` only the redirect on the old name runs (§12). Whoever adds a
deployment next, staging or otherwise, starts from three things the previews
taught; the route they
used is in the history of `deploy.yml`, before `aecdb30`.

- **A clone does not carry over the settings of the source.** `components`
  is on the exclusion list of the clone, together with `name`, `subdomain`,
  `base-domain`, `domain-format`, `issuer` and `backup`; the new deployment
  gets only the `{reference, image}` pairs from the API call. Everything
  under `deployments[].components[]` falls away, and without
  `TOON_CONTENT_ROOT`, `TOON_SESSION_SECRET` and `TOON_AUDIT_PEPPER` the pod
  does not start. What may be the same everywhere goes component-wide
  (`zadctl env add -c beheer`, without `--deployment`); `TOON_BASE_URL` and
  `TOON_CONTENT_BASE_URL` differ per deployment.
- **The three secrets are never shared.** A deployment that inherits
  `TOON_SESSION_SECRET`, `TOON_AUDIT_PEPPER` and `TOON_AUDIT_IP_KEY` from
  production lets whatever code runs there mint session cookies production
  accepts and decrypt production's audited IP addresses. The same holds for
  `TOON_AUDIT_PEPPER_PREVIOUS` and `TOON_AUDIT_IP_KEY_PREVIOUS`. Write its own at
  the deployment layer (§5) before the first rollout:
  `:upsert-deployment?rollout=false` puts the deployment in the project file
  without a pod, and the values endpoint answers 404 until it is there.
- **The database is per deployment.** The platform composes
  `{project}_{deployment}` and provisions a user and password for each
  (`opi/utils/naming.py` in `RijksICTGilde/RIG-Cluster`), and `TOON_DB_URL`
  is an alias over those per-deployment variables (§4). Still a question for
  the platform team: whether the shared database server keeps one
  deployment's account out of another's database at the PostgreSQL level.

### Pull request previews

The label `preview` on a pull request from this repository rolls it out to
deployment `pr-<n>` in the project `toond-zrj` ("toon-development"), which
holds no production. Every later green run of "Test and deploy" on the pull
request updates it. Taking the label off, or closing the pull request, deletes
the deployment and its volume. ZAD only marks its database for deletion:
labelling the same pull request again within ZAD's grace period brings that
database back, and only a ZAD platform administrator can purge it ("The
deployment `beta`" below). `.github/workflows/preview.yml` does all of it;
TDR-0012 has the why.

A preview has two components, because a component on the cluster wildcard
gets one host:

- `beheer`, the Toon image of the pull request, by digest, on
  `https://beheer-pr-<n>-toond-zrj.rig.prd1.gn2.quattro.rijksapps.nl`;
- `site`, an HAProxy with `containers/preview-proxy/haproxy.cfg` that hands
  every request to the Service `pr-<n>-beheer:8080`, on
  `https://site-pr-<n>-toond-zrj.rig.prd1.gn2.quattro.rijksapps.nl`. Measured
  (proof P3 of #228): `Host` arrives unchanged, the proxy adds no
  `X-Forwarded-For` line of its own, `X-Forwarded-Proto: https` stays, and
  no query string is logged.

Toon runs there with `TOON_ENVIRONMENT=preview`: every production requirement
holds, and on top the entrypoint seeds the demo data into an empty database
(only the image of a pull request or of `beta` below, built with `--target
preview`, carries the seed; a production image run as a preview refuses to
start), a
first sign-in makes an editor of the demo group `rijksoverheid`, and only a
platform administrator can turn shielding off (`docs/security.md`, "Pull
request previews").

The workflow writes, per preview and with rollout off until everything is
there: `TOON_BASE_URL`, `TOON_CONTENT_BASE_URL` and three secrets of its own
(`TOON_SESSION_SECRET`, `TOON_AUDIT_PEPPER`, `TOON_AUDIT_IP_KEY`) on `beheer`,
and `TOON_APP` on `site`, all at the deployment layer. The secrets are made
once and never rotated, and nothing secret is shared between previews.

Set up once, outside the workflow:

- Component `beheer`: port 8080; services `publish-on-web`, `keycloak`,
  `postgresql-database` and `persistent-storage` (1Gi, mounted on
  `/content`); the alias `TOON_DB_URL` as in §4; component-wide
  `TOON_ENVIRONMENT=preview`, `TOON_BEHIND_PROXY=true`,
  `TOON_OIDC_ISS_REQUIRED=true`, `TOON_OIDC_CLIENT_AUTH=client_secret_post`,
  `TOON_OIDC_REQUIRED_ACR=` (empty), `TOON_OIDC_RP_LOGOUT=false`,
  `TOON_CONTENT_ROOT=/content` and `TOON_BOOTSTRAP_ADMIN_SUB`, the sub of the
  platform administrator for every preview in the realm of the project's
  Keycloak client.
- Component `site`: port 8080, services `publish-on-web` and `keycloak` (only
  a component with `keycloak` counts as a redirect URI), and the attachment
  `preview-proxy` from `containers/preview-proxy/haproxy.cfg` on
  `/usr/local/etc/haproxy/haproxy.cfg`.
- Sleep mode on the project for `pr-*` only, so `beta` below stays awake. A
  preview goes to sleep 24 hours after its last rollout or wake-up, also when
  it is in use. `waker-component` is `beheer`: with two components on the web
  ZAD places no waker unless that is set. A visit to the admin address of a
  sleeping preview then gets the platform's wake-up page, with a button that
  wakes the whole preview. The content address has no waker and answers 503,
  "Applicatie niet gevonden", until the preview is awake.
  `zadctl service sleep-mode wake pr-<number>` wakes it too, and so does a new
  rollout. The wake-up page answers 200, which is why the workflow checks for
  Toon's own `{"status": "ok"}` on `/-/healthz`, and for the neutral 404 on
  the same path of the content host.
- On GitHub: the environment `preview` (deployment branch `beta`) with the
  secret `ZAD_PREVIEW_API_KEY`, the key of `toond-zrj` and never
  production's (the steps hand it to zadctl as its `ZAD_API_KEY` variable,
  never as an argument); the repository variable `ZAD_PREVIEW_PROJECT_ID=toond-zrj` (a repository
  variable, because the job that decides whether a pull request wants a
  preview runs without the environment); and the label `preview`.

Not known (#227, question 4): whether the shared PostgreSQL server keeps the
role of one project out of another project's database.
Nothing in a preview is pointed at production to find out.

### The deployment `beta`

Every merge to `beta` rolls that commit out to the deployment `beta` in the
same project, so colleagues see what the next release holds (TDR-0016):

- Admin: `https://beheer-beta-toond-zrj.rig.prd1.gn2.quattro.rijksapps.nl`
- Sites: `https://site-beta-toond-zrj.rig.prd1.gn2.quattro.rijksapps.nl`

The job `beta` in `.github/workflows/preview.yml` does it, with the steps of
a preview: once "Test and deploy" has passed for the push, and only while
that push is still the head of `beta` (a rerun of an older run rolls
nothing back). It rolls out the image tagged `beta` by digest, after
checking that its revision label is that commit and that `deploy.yml`
attested it on `refs/heads/beta`. `deploy.yml` builds that image on every
push to `beta`, from the `preview` target, beside the runtime image a
release builds again from its tag. Rollouts never overlap: one runs, the
newest waits, and anything in between is skipped.

The deployment is never torn down. Its database, volume and secrets
persist between rollouts, so every rollout migrates a database that holds
the data of the last one, and the demo seed ran only on the first. A
migration that fails on existing data fails here, before a release.

Deleting the deployment does not reset it. ZAD only marks a deleted
deployment's database for deletion, with a grace period, and a deployment
created again under the same name within it gets the old database back:
the seed finds it not empty and seeds nothing, and Alembic finds nothing
to migrate. Purging the marked database takes a ZAD platform
administrator; a project key cannot. A real reset therefore needs the
platform team to purge the database of `beta`. A deployment under a new
name starts with an empty database.

## 9. Storage sizing

Toon's content volume is **10Gi**, granted by the platform team. The
`persistent-storage` catalogue still offers 50Mi, 100Mi, 250Mi, 500Mi and 1Gi,
and a volume can grow but not shrink (source: RIG-Cluster,
`operations-manager/python/opi/services/catalog/shared/storage.py`,
`STORAGE_SIZES`). The platform refuses a size above 1Gi on its API with a 422,
but does not judge a project file that is already stored, so the 10Gi stands
as long as nobody saves this service again through the portal or the API. The
volume is ReadWriteOnce on `ocs-storagecluster-ceph-rbd`, the number of replicas is
fixed hard at 1, and as soon as a component has a persistent volume the
platform switches the rollout strategy to `Recreate` itself (so a short
interruption on every deploy).

Of those 10240 MiB, the reserve (`TOON_STORAGE_MIN_FREE_BYTES`, 100 MiB) and one
deploy of the maximum size in flight (200 MiB unpacked) are never available to
stored versions, so roughly 9.7 GiB is left for all sites together, previews
included (about 9.6 GiB while the upload of such a deploy sits next to what it
unpacks). At the default site quota that is some nineteen sites at their
maximum.

What one site can hold is bounded twice. `TOON_SITE_MAX_BYTES` (500 MiB by
default, also on ZAD) caps all its versions together, as stored: text files
count compressed (design.md §5.4a). Every night at 03:00 UTC the
cleanup job removes the live versions beyond the current one and the ones
before it that the site keeps, row and files, with a `version_cleanup` row in
the audit log. That number is `TOON_LIVE_VERSIONS_KEPT` (5) for every site,
unless a site admin set one of its own on the site's Versions tab (`0` keeps
everything for that site). The current live version always stays,
also after a rollback to an older one. Previews are not counted in that
number; they expire after 30 days on their own. A site publishing 13 MB at a
time therefore settles at about six live versions (some 80 MB) plus its
previews, where without the cleanup it would reach the quota after some 38
deploys and then be refused until someone intervened. Size the volume for the
number of sites times that settled size, plus the floor and one full deploy
(§5), and keep an eye on sites with a larger number of their own. Setting
`TOON_LIVE_VERSIONS_KEPT=0` keeps every live version of the sites without
their own number, and then the quota is their only bound.

The candidate sites are 1 to 13 MB now, but every kept version and every
preview counts towards the volume. Toon writes to that one volume and nowhere
else (`ContentStore` is a plain filesystem class). More room than 10Gi would need a
larger grant from the platform team or storage other than a volume; the quota and the cleanup
above are what keep the volume from filling.

The number of replicas is not a setting of the project on ZAD: the schema has
no `replicas` field and the Operations Manager renders 1 (0 if the component is
turned off), whatever the storage is. So ReadWriteOnce is not the binding
restriction here, and a second pod is a question for the platform team.

So keep an eye on how full the volume is from day one: `/-/healthz`, the log and
the platform administrator's view on "Platformbeheer" (`/-/platform`) all report it (§5, "Content
volume").

## 10. What is still open

Questions for the platform team, with what we do for now as long as the answer
is not there:

1. **Answered.** The `persistent-storage` catalogue offers at most 1Gi per
   volume, and a volume can grow but not shrink (RIG-Cluster,
   `operations-manager/python/opi/services/catalog/shared/storage.py`). The
   platform team granted Toon 10Gi outside that catalogue (§9). What stays
   open is whether there is a ReadWriteMany option and whether a component can
   run more than one replica: the project schema has no `replicas` field and
   the platform renders 1 hard (§9). For now: 10Gi, one pod, the default site
   quota of 500 MiB, and the signals of §5 ("Content volume") to see it fill up.
2. **Can the Keycloak client of the project be set to `client-jwt`
   (private_key_jwt with JWKS) and to exact-match redirect URIs?**
   Self-service does not offer that. For now: `client_secret_post`, with
   wildcard redirect URIs, as a documented deviation from the OAuth NL
   profile. Exact URIs can be added next to the wildcard ones (§6), but the
   wildcard for every host stays. A new client now has `directAccessGrants`
   and service accounts off, and the Keycloak service has the options
   `direct-access-grants` and `service-accounts` to turn them on. A client
   that exists keeps the flows it was created with. The old default had both
   on, so Toon's client may still have them: check it in the console (Clients
   -> `<client>` -> Settings, Capability config).
3. **Can the realm pass on an `acr` value that belongs to SSO Rijk?** SSO Rijk
   is SAML and delivers no acr; the ZAD Keycloak advertises `0` and `1`. For
   now: no acr check, logged explicitly at startup.
4. **Answered, by measuring.** The HAProxy router runs `option forwardfor`
   under its Append policy, and adds an `X-Forwarded-For` line of its own
   behind whatever the client sent rather than extending it. A client-supplied
   header therefore arrives untouched, one line earlier. Measured on
   2026-09-30 against `plak.rijks.app`: a plain request was recorded under the
   real address, one carrying `X-Forwarded-For: 203.0.113.99` under that
   invented one, because the derivation read the header with `headers.get`,
   which returns the first line only. `TOON_BEHIND_PROXY` replaced the
   CIDR list: which entry to read is known, the router's range is not and
   cannot be had, because the router pods sit on the cluster pod network.
5. **What does the router log at the edge, and can a tenant request that?**
   `zadctl logs` delivers container logs only. For now: the app itself logs no
   query strings (`--no-access-log`, because a secret link is in `?key=`), so
   there is no second source.
6. **Is there an acceptance environment of SSO Rijk or of the `rig-platform`
   realm?** None was found; the sandbox authenticates against the production
   realm. For now: the mock OIDC in the dev stack, plus the production realm
   for the real check.

## 11. Exit strategy

Toon holds three things, and each one can be taken off ZAD:

- **The image.** An OCI image, built from `containers/toon/Containerfile` and
  published to GHCR, attested and with an SBOM (`docs/security.md`, "Supply
  chain"). Any container platform can run it: nothing in it is specific to ZAD.
- **The database.** A PostgreSQL 16 database, `pg_dump` and `pg_restore` move
  it. The app runs the migrations itself at start (§7), so an empty database
  gets the current schema.
- **The content.** The files on the content volume (`TOON_CONTENT_ROOT`), a
  plain directory tree: copy it, keeping the layout, to the new volume.

What ties them together is the environment contract of §5: the `TOON_*`
variables, the secrets (`TOON_SESSION_SECRET`, `TOON_AUDIT_PEPPER`,
`TOON_AUDIT_IP_KEY`, the OIDC client) and one OIDC provider with the two
redirect URIs of §6. Carry the pepper and the IP key over unchanged, with
their `_PREVIOUS` lists if there are any, or the pseudonyms in the audit log
stop matching and the encrypted IP addresses can no longer be read.

Two properties to know when planning a move or a failure:

- **State lives in process memory.** Process memory decides who is signed in,
  and the replay cache of the back-channel logout sits there too, so Toon runs
  as one replica. Sessions are also in the database, sealed, and survive a
  restart as long as `TOON_SESSION_SECRET` stays the same and
  `TOON_IDP_RECHECK_SECONDS` is not `0`. After a move with a
  new secret everyone signs in again.
- **The probe is a TCP probe.** It only sees that the port answers, not that
  the app is healthy, so a degraded app stays in rotation. That is an
  availability risk we accept for now. `/-/healthz` shows the state, but
  nothing on the platform reads it (§5, "Content volume").

## 12. The old name

Toon was called Plak. `productie` moved from the subdomain `plak` to `toon`
(§3), and the ZAD project keeps its internal name `plak-jr3`, because
renaming a project means a new one. Two small deployments answer on the old
subdomain, both of the component `wacht`. That component has only
`publish-on-web`, and runs the `haproxy-redirect` image with
`deploy/old-hosts-haproxy.cfg` as an attachment:

| Deployment | `domain-format` | Host |
|---|---|---|
| `oud` | `component.subdomain`, with `root-component: wacht` | `plak.rijks.app`, and `wacht.plak.rijks.app` |
| `beheer` | `deployment.subdomain` | `beheer.plak.rijks.app` |

There are two because `component.subdomain` takes the first label from the
component, and `beheer` in this project is the app, with its database, Keycloak
and volume. `deployment.subdomain` takes it from the deployment and writes no
claim, so it does not collide with `oud`, which holds the claim on `plak`.

Together they redirect every read on the old hosts to the same path and query
on `toon.rijks.app` and `beheer.toon.rijks.app`, apart from their own probes on
`/healthz` and `/readyz`. A write (`POST`, `PUT`, `PATCH`, `DELETE`) gets a `410`
with problem+json that names the new host, because a client that publishes does
not follow a redirect.

```bash
zadctl attachment assign old-hosts-haproxy wacht \
  --from-file deploy/old-hosts-haproxy.cfg \
  --mount-path /usr/local/etc/haproxy/haproxy.cfg
```

Nothing connects the file in the repository to the pods. A change is uploaded
again with `--replace`, followed by `zadctl deployment refresh` of both.

- **The subdomain `plak` stays claimed for now.** Both old
  hosts sent HSTS for a year with `includeSubDomains`, so a browser that visited
  them in that year refuses to continue past a certificate error on them. The
  certificate comes from the ingress of ZAD for as long as the redirect
  deployments exist. If someone else claimed `plak.rijks.app`, they would answer
  for every old link, bookmark and client, with the keys in old secret links.
  Deleting `oud` releases the claim, so that is a decision of its own, not part
  of a cleanup.
- **The redirect logs without the query.** The key of a secret link sits in the
  query, and an old link still sends it to the old host. The `haproxy-redirect`
  image logs the whole request line as it comes (`option httplog`), so that key
  would land in the log of this project. The file replaces that with a log
  format without the query, so the attachment has to be there before the
  redirect takes traffic.
- **The back-channel logout URL moves too.** It names the new admin host (§6a),
  because logging out must not depend on a redirect.
- **`DigiGilde` never gets a repository named `plak` again.** GitHub
  redirects web traffic and git operations from the old address of a renamed
  repository, which keeps old links, git remotes and install commands
  working. It stops redirecting as soon as a new repository takes the old
  name.

### Updating the redirect image

The tag that `oud` and `beheer` run is pinned in
`deploy/old-hosts-redirect/Containerfile`, which is never built. It is there
so Dependabot sees the image: a monthly pull request of its own bumps tag and
digest together. Two checks watch that file: the job `containers` in `ci.yml`
runs `haproxy -c` on `deploy/old-hosts-haproxy.cfg` with the pinned image, and
`scan.yml` scans the pinned image every day with the same trivy gate as the
Toon image. A red daily run on `redirect-image` usually means a fixed tag
exists. Bump it by hand then, rather than waiting for Dependabot.

Merging a bump changes nothing on ZAD. Roll it out when you merge, so the
Containerfile stays what runs. The attachment replaces the `haproxy.cfg` of
the image, so a new tag only changes the HAProxy binary and the OS packages.

Run from the directory with `.env.zadctl`. That file sets `ZAD_ROLLOUT=false`,
so `--rollout` is explicit here. `update-image` on a production deployment
needs the role Ops (or Ops CI) and no 2FA. A restart empties the log of the
pod, so read what you still need from it first (issue #230).

```bash
TAG=2026.12.01   # the tag from the Dependabot pull request
IMAGE=ghcr.io/rijksictgilde/haproxy-redirect:$TAG

zadctl project pending
zadctl --rollout deployment update-image beheer --component wacht --image "$IMAGE"
zadctl deployment describe beheer
# run the checks below for beheer.plak.rijks.app, then roll out oud
zadctl --rollout deployment update-image oud --component wacht --image "$IMAGE"
zadctl deployment describe oud
```

`update-image` returns before the rollout is healthy, so wait until `describe`
says `Healthy` with no errors before the checks mean anything. A first pull
through the registry proxy of ZAD (`rcr.rijksapps.nl`) can give a `502` once
and recover by itself.

The checks, with the output the current tag gives. Use a path outside
`/-/api/`, so they do not count as API requests in the log reading of #230.

```bash
curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' 'https://plak.rijks.app/image-check/?key=PROBE'
# 302 https://toon.rijks.app/image-check/?key=PROBE
curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' 'https://beheer.plak.rijks.app/image-check/?key=PROBE'
# 302 https://beheer.toon.rijks.app/image-check/?key=PROBE

curl -s -w ' %{http_code}\n' https://plak.rijks.app/healthz
# ok 200
curl -s -w ' %{http_code}\n' https://beheer.plak.rijks.app/healthz
# ok 200

curl -s -o /dev/null -X POST -w '%{http_code} %{content_type}\n' https://plak.rijks.app/image-check/
# 410 application/problem+json
curl -s -o /dev/null -X POST -w '%{http_code} %{content_type}\n' https://beheer.plak.rijks.app/image-check/
# 410 application/problem+json

zadctl logs oud -n 1000 | grep -c PROBE
# 0: the query stays out of the log
zadctl logs oud -n 1000 | grep -c image-check
# at least 1: the request is logged, without its query
```

Repeat the two `zadctl logs` lines for `beheer`.

## See also

- `deploy/toon-project.example.yaml`: the project file with comments.
- `docs/security.md`: the security checklist, including the headers the app
  sets itself because there is no nginx in front of it any more.
- `docs/local-development.md`: the dev stack with two hosts on `:8080`.
