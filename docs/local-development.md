# Local development

This document describes how to run and test Toon locally.

## Prerequisites

- **Podman** (not Docker; see the global instructions). Install Podman
  and make sure the Podman machine is running on macOS/Windows
  (`podman machine start`).
- `uv`; it installs the Python 3.15 that `.python-version` asks for. The
  CLI supports 3.12 and up, and CI runs its tests on each of those.
- Node.js with npm, for the frontend.
- `just` (justfile runner) for the usual commands.
- Two hostnames pointing at 127.0.0.1 (spec §4a: two origins; the app
  separates them itself on the `Host` header): `beheer.toon.localhost` and
  `toon.localhost`. macOS and most Linux resolvers resolve everything under
  `.localhost` themselves, so usually you need to do nothing. If you get a
  DNS error, put them in `/etc/hosts`:

  ```
  127.0.0.1 beheer.toon.localhost
  127.0.0.1 toon.localhost
  ```
- A built SPA: `just build-spa` (npm run build) fills `frontend/dist`,
  which the compose stack mounts read-only into the app container. Without
  that directory the admin host answers with a 503 and a clear message.
  The same build writes the site feedback widget, `frontend/dist/feedback-widget.js`
  (`frontend/vite.widget.config.ts`). The app reads that file once, at
  startup, so after a new build of the widget restart the app container:
  `podman compose -f dev/compose.yml restart app`. Without the file every page
  goes out without the widget, and the app logs one warning at startup.

## Commit hooks

`.pre-commit-config.yaml` holds the gate that the CI job `pre-commit`
also runs. Install it once per clone:

```bash
uvx pre-commit install
```

From then on every `git commit` runs ruff, the ty type check, the
whitespace and end-of-file fixers, the YAML/JSON/TOML checks, a gitleaks
scan of the staged diff and the em dash/en dash check.
`uvx pre-commit run ty --all-files` runs only the type check: ty on
`backend/src`, configured under `[tool.ty]` in `backend/pyproject.toml`
(TDR-0017).
`uvx pre-commit run --all-files` runs the whole set over the tree, which
is what CI does. The gitleaks hook is the one that only works locally:
it reads the staged diff, so with `--all-files` there is nothing for it
to see. CI covers secrets in its own job (`secret-scan`), which scans
the working tree and the commits a pull request adds, because
`git commit --no-verify` walks past the local hook.

Both use `.gitleaks.toml`: the default rule set plus an allowlist for
`dev/.secrets/` and `frontend/dist/`, the two gitignored directories a
working-tree scan would otherwise trip over, and one for the highlight links
(`#toon-feedback=`) in the eval prompts under `plugin/evals/`, which the rule
`grafana-api-key` takes for a key.

Building the gitleaks hook needs a Go toolchain on the first run. Every
hook revision is pinned to a commit SHA; Dependabot bumps them.

## Starting the dev stack

```bash
./dev/up.sh
```

This script:

1. Checks that Podman is present and that the Podman machine is running
   (macOS/Windows).
2. Picks the mock OIDC config: with `TOON_MOCK_INTERACTIVE_LOGIN=1` it
   exports `TOON_MOCK_CONFIG=./mock-oidc-config.interactive.json`, and
   otherwise nothing, so compose falls back to its default
   `dev/mock-oidc-config.json`. Both files are checked in, so a bare
   `podman compose -f dev/compose.yml up` works too.
3. Generates dev secrets once in `dev/.secrets/` (outside git):
   a PostgreSQL password, a session secret, an audit pepper, and an
   RSA key for `private_key_jwt` (the mock OIDC server does not verify
   client authentication, but the app configures it like production
   anyway). Existing secrets are reused, not overwritten.
4. Starts `podman compose -f dev/compose.yml up --build`.

On a first run building the images takes a while; later runs are
faster thanks to the Podman build cache.

The app reads its settings from `TOON_<NAME>` environment variables, and
`dev/secrets.sh` writes the dev secrets under those names. The compose project,
the database and its role are called `toon`, where they were `plak`. A stack
from before the rename keeps its volumes under the old project name, and its
secret files name the old database and role, older ones under the `PLAK_` names
the app no longer reads. A fresh database with those files fails in
`dev/postgres-init`, and `e2e/run.sh` starts a fresh one every time, so start
from scratch: run `podman compose -p plak -f dev/compose.yml down -v`, remove
`dev/.secrets/`, then run `./dev/up.sh`.

## Seeding dev content

A fresh or migrated database is empty, and an empty admin SPA shows
nothing of the role model or the access settings. `just seed` puts a
complete example environment in it in a few seconds:

```bash
just seed
```

The recipe pipes `dev/seed.py` into the running app container; that one
already has the `toon` package, the `TOON_*` environment and the content
volume. So the stack has to be up (`./dev/up.sh`).

**The seed is destructive and repeatable.** It first wipes every group and
every member (with everything hanging off them: sites, versions, previews,
invitees, secret links, linked repositories, CLI sessions and feedback
items with their replies and screenshots) plus the
matching version directories on the content volume, and then puts the whole
set down again. The audit log is left untouched: the triggers from
`0001_base` refuse every UPDATE and every DELETE within the retention
period, and an audit trail that a script can rewrite is worth nothing.
The script refuses to run outside `TOON_ENVIRONMENT=dev`.

What ends up there:

| Group | Default base | Sites |
|---|---|---|
| `rijksoverheid` | `public` | `jaarverslag` (base `public`, live + 2 previews), `kerncijfers` (base `nobody` plus secret links), `evaluatie` (base `nobody` plus invitees) |
| `inspectie` | `site_team` | `toezichtrapport` (base `site_team` plus secret links and invitees), `werkinstructies` (base `sso`, nothing live yet) |

  The base is the one choice ("who can view this site?"), the secret links
  and the invitees are the exceptions that can be added to it independently.
  `toezichtrapport` shows the combination that could not be expressed with
  a single level: the site team always gets in, and alongside that there is
  a link for someone who cannot log in at all and a reviewer on the invitee
  list.

- **Roles side by side in one group.** In `rijksoverheid` Dev Beheerder is
  `admin`, Sanne Jansen `editor` and Tim de Vries `reader`.
- **A site role only.** Noor Bakker is not a group member anywhere, but is
  `editor` on `evaluatie`. A site role adds to the group role and never
  subtracts from it, so she only gets in at that one site.
- **A deactivated member.** Kim Visser is on `deactivated`, so that
  `/-/platform` has something to do.
- **The person logging in.** The user from `TOON_BOOTSTRAP_ADMIN_SUB`
  (default `dev-beheerder`) is platform administrator and group
  administrator of `rijksoverheid`, and deliberately not a member of
  `inspectie`. That way you see the difference between "platform
  administrator sees everything" and real group membership right away.
  He is also on the invitee list of `evaluatie`, so that route can be
  tested with the mock login.
- **Real bundles.** The versions go through the normal ingest path: the
  seed builds the `.tar.gz` in memory, there is no bundle in the repo.
- **Previews.** `pr-42` inherits the access of the site, `pr-77` has its
  own override that is stricter: base `site_team` without exceptions. An
  override is always the whole access, never a base from the preview with
  exceptions from the site.
- **Feedback.** `jaarverslag` takes feedback on its previews and its live
  site, from anyone who can view them ("Ook zonder naam", without a name).
  Its items on `pr-42`, `pr-77` and the live site cover every kind,
  status and author kind, with
  replies and a screenshot. The item with an account is Dev
  Beheerder's own, so after the consent page the widget's "Mijn feedback"
  shows it with the dev login. The output prints the Feedback tab URL.

The secret link of `kerncijfers` is shown once, at the bottom of the
output, and cannot be reconstructed afterwards. Instead of a deploy
token the seed prints how to log in with `toon login` to publish from
your own machine (device flow, linking on `/cli-link`).

Checking that it is there, without a browser:

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://toon.localhost:8080/rijksoverheid/jaarverslag/
curl -s -o /dev/null -w '%{http_code}\n' http://toon.localhost:8080/rijksoverheid/jaarverslag/_preview/pr-42/
```

`backend/tests/test_dev_seed.py` runs the same seed against the
testcontainer database, so that a schema change which breaks the script
fails in `just test` and not only when someone wants their dev environment
back.

## Trying site feedback

The seed switches feedback on for `rijksoverheid/jaarverslag`, on its
previews and its live site. Open one of them in a browser, for instance
`http://toon.localhost:8080/rijksoverheid/jaarverslag/_preview/pr-42/`: the
button sits at the bottom right of the page. The settings are on the site's
"Feedback" tab on `http://beheer.toon.localhost:8080`. The widget only goes into a
navigation the browser marks with `Sec-Fetch-Dest: document`, so `curl` gets
the page without it, unless you send that header yourself:

```bash
curl -s -H 'Sec-Fetch-Dest: document' http://toon.localhost:8080/rijksoverheid/jaarverslag/_preview/pr-42/ | grep -o '<script src="/-/feedback/[^"]*"'
```

The seed sets "Wie mag feedback geven" (who may give feedback) to "Ook
zonder naam" (also without a name), so the menu lets you send straight
away. "Met je account versturen" (send with your account) takes you through
the login, which the mock OIDC server does at once, to Toon's consent page.
Its form shows after a second and takes a tick in its box before "Ja, met
mijn account" (yes, with my account) does anything. What comes in shows on
the "Feedback" tab, and from the terminal:

```bash
toon login --host http://beheer.toon.localhost:8080
toon feedback list --site rijksoverheid/jaarverslag --host http://beheer.toon.localhost:8080
```

Pages get no widget when `TOON_BASE_URL` is not set: its link to the privacy
statement has to be an absolute address. `dev/compose.yml` sets it.

### Email about new feedback

The dev stack sends notification email to Mailpit, which keeps every
message and delivers none: its inbox is on `http://localhost:8025`. Turn
email on for yourself on the profile page, a group or the site's "Feedback"
tab, give feedback on a page of a site you have a role on, and the message
shows in Mailpit once the site's window has passed: ten minutes after the
first new item, and the job looks once a minute. For a quicker round, set
`TOON_FEEDBACK_EMAIL_WINDOW_MINUTES: "0"` under the app in
`dev/compose.yml`, which sends a message per item. Only a member with an
address the mock IdP marked as verified gets mail, and never about
feedback they gave with their own account. Mailpit offers no STARTTLS, so
the stack runs with `TOON_SMTP_TLS=none`, as ZAD's relay needs today.

Mattermost stays off in the dev stack: `TOON_FEEDBACK_WEBHOOK_HOSTS` is not
set, so the admin interface offers no webhook. The backend tests post to a
local fake receiver instead (`backend/tests/test_notifications_job.py`).

## Compose topology

The app serves everything itself: content via `FileResponse` (Range,
ETag/304, the fixed header set from spec §5), the built admin SPA on the
root of the admin host (spec §9 headers, `TOON_SPA_PATH`) and the host
separation of spec §4a (content paths only on the content host, the SPA
and the platform routes only on the admin host, otherwise the neutral 404). That
is necessary because ZAD knows one container per component, without
sidecar, shared volume or
ConfigMap; there is no X-Accel-Redirect.

One path on the content host is neither content nor a 404: the root `/`
redirects to the landing page on the admin host from `TOON_BASE_URL`
(`platform/pages.py`).
The root of the admin host is the SPA, which shows the landing page itself.
To check without a browser:

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://toon.localhost:8080/          # 302 to the admin host
curl -s -o /dev/null -w '%{http_code}\n' http://beheer.toon.localhost:8080/   # 200, the SPA
```

nginx stays in the dev stack only as a dumb reverse proxy: it passes the
`Host` header and the `X-Forwarded-*` headers on to the app and provides
the `oidc.toon.localhost` alias for the mock OIDC. The admin host
(`beheer.toon.localhost`) and the content host (`toon.localhost`) both
point at the same nginx on port `8080`; the app makes the distinction.

```
┌───────────────────────────┐      ┌─────────────┐      ┌──────────────┐
│    nginx (dumb proxy)     │─────▶│     app     │─────▶│  postgres    │
│  beheer.toon.localhost    │◀─────│  (FastAPI)  │      │  (16)        │
│  toon.localhost     :8080 │      │ content+SPA │      └──────────────┘
└───────────────────────────┘      └──┬───────┬──┘
                                      │       │ OIDC (via alias oidc.toon.localhost)
                          content-    │       ▼
                          volume ◀────┘  ┌──────────────┐
                          + frontend/dist│  mock-oidc   │
                          (read-only)    │  :8081       │
                                         └──────────────┘
```

- **nginx**: `containers/nginx-dev/Containerfile` (nginx-unprivileged),
  listens on `127.0.0.1:8080`. Two server blocks (admin host and
  default/content host, `containers/nginx-dev/nginx.conf`) that proxy
  everything 1-to-1 to the app, plus the oidc alias block. No SPA root, no
  SPA logic, no internal location. Only `/healthz-proxy` is nginx's
  own (the e2e runner waits on it).
- **app**: `containers/toon/Containerfile` (multi-stage: a node stage builds the
  SPA and puts it in the image at `/app/spa`; `uv` for the backend; the
  build context is the repo root). Does route resolution, the access
  decision, audit, file resolution and the streaming itself. In compose the
  app gets `./frontend/dist` mounted read-only at `/spa`
  (`TOON_SPA_PATH=/spa`), so that `just build-spa` is visible without a
  rebuild, apart from the feedback widget, which the app reads at startup (a
  new one needs a restart of the app container, see "Prerequisites"). The
  same holds for the backend: `./backend/src` is read-only at
  `/app/src` and uvicorn runs with `--reload`, so a change in Python code
  is there within seconds. That polls (`WATCHFILES_FORCE_POLLING`), because
  over the mount from macOS inotify events do not reach the container. A
  new migration or a changed dependency still needs `podman compose -f
  dev/compose.yml build`, because the migration service runs from the
  image. Gets `TOON_BASE_URL` (the admin host) and
  `TOON_CONTENT_BASE_URL` (the content host) for `TrustedHostMiddleware`,
  the host separation and the Origin check. Security headers (HSTS only on
  https, `Permissions-Policy`, COOP and `frame-ancestors` on the admin host)
  the app sets itself.
- **postgres**: PostgreSQL 16, with a healthcheck (`pg_isready`) that
  the app waits for.
- **mock-oidc**: `ghcr.io/navikt/mock-oauth2-server`, configured via
  the file `TOON_MOCK_CONFIG` points at (default
  `dev/mock-oidc-config.json`), reachable on `127.0.0.1:8081`.

- **mailpit**: `docker.io/axllent/mailpit`, takes the app's SMTP on port
  1025 inside the stack and shows what it caught on `127.0.0.1:8025`.

The ports are bound explicitly to `127.0.0.1`, not to all interfaces:
the dev stack is not meant to be reachable from outside your own
machine.

| Port | Service | Purpose |
|---|---|---|
| `127.0.0.1:8080` | nginx | `beheer.toon.localhost`: SPA and API; `toon.localhost`: content |
| `127.0.0.1:8081` | mock-oidc | OIDC discovery and tokens (reachable separately for debugging) |
| `127.0.0.1:8025` | mailpit | The inbox of every email the app sent |

## Mock login as dev administrator

`dev/mock-oidc-config.json` configures the mock OIDC server with a
fixed `tokenCallback` that gives every login the same claims:

```json
{
  "sub": "dev-beheerder",
  "acr": "http://eidas.europa.eu/LoA/substantial",
  "email": "beheerder@toon.local",
  "email_verified": true
}
```

The app container gets `TOON_BOOTSTRAP_ADMIN_SUB=dev-beheerder`
(see `dev/compose.yml`), so this sub record automatically gets the
platform role `admin` and status `active` on the first login
(spec §7, bootstrap). Log in via
`http://beheer.toon.localhost:8080/-/login`; there is no
choice screen, every login comes in as `dev-beheerder`.

Alongside the `authorization_code` rule, the mock server has the same rule for
`refresh_token`, because the periodic revalidation with the IdP
(`TOON_IDP_RECHECK_SECONDS`, `auth/revalidation.py`) refreshes with it.
Without that rule the mock would answer a refresh with different claims and
the revalidation would drop the session on a sub mismatch.

To test other member profiles (a deactivated member or an ordinary
group member, for instance), adjust `tokenCallbacks` with an extra
`requestMappings` rule on a different `scope` value, or deactivate a
second sub via `/-/platform` after a first visit with that sub.
The login screen below is the quicker route.

### The login screen of the mock, for manual testing

`interactiveLogin` is `false` by default and stays that way: the e2e suite
logs in without a screen and would hang on one. For testing by hand you turn
it on for one run:

```bash
TOON_MOCK_INTERACTIVE_LOGIN=1 ./dev/up.sh
```

`dev/up.sh` then exports `TOON_MOCK_CONFIG=./mock-oidc-config.interactive.json`
instead of leaving compose on its default `dev/mock-oidc-config.json`, and says
which of the two it took. The variable is read once, at startup; without it the
next `./dev/up.sh` is silent again.

What changes: `/-/login` now lands on "Inloggen als persona"
(`dev/mock-oidc-login.html`, mounted into the mock and named by
`loginPagePath`). It has one button per member `dev/seed.py` creates, from
`dev-beheerder` to the deactivated `dev-ontslagen`, plus `dev-nieuw`, a
visitor the seed does not know, and an "Andere naam" field for any other
subject. A button posts the sub as `username` and the seed's email and name
as `claims`, so the session matches the seeded member. The free field
sends `<subject>@toon.local` as its email. The config adds `acr` at the
required level and `email_verified`. `test_dev_seed.py` keeps the page and
the seed in step. The page remembers your last pick in the browser only to
focus that button, it never logs in by itself.

This is a manual testing aid, nothing more. It is not a login screen of Toon
itself, it authenticates nobody, and it exists only in the dev stack.
Two things to know while using it:

- Do not run the e2e suite against a stack started this way. That suite has
  its own stack and its own config (`e2e/mock-oidc-config.e2e.json`), so
  `just e2e` is unaffected either way.
- The periodic revalidation against the IdP (`TOON_IDP_RECHECK_SECONDS`,
  default 900) refreshes with a `refresh_token` grant. The mock keeps the
  login behind its refresh token, so the refresh returns the same `sub`,
  email and name and the session survives.

## OIDC configuration

The app is an OIDC client (authorization code + PKCE). The settings
live as `TOON_OIDC_*` in the environment; `dev/compose.yml` and
`dev/.secrets/app.env` fill them for the dev stack.

| Variable | Meaning |
|---|---|
| `TOON_OIDC_ISSUER` | Issuer URL of the OP, exactly equal to `issuer` in the discovery metadata |
| `TOON_OIDC_CLIENT_ID` | Client id at the OP |
| `TOON_OIDC_CLIENT_AUTH` | Client authentication at the token endpoint: `private_key_jwt` (default), `client_secret_post` or `client_secret_basic` |
| `TOON_OIDC_CLIENT_PRIVATE_JWK` | Private RSA or EC key (JSON) for `private_key_jwt`; required with that method, not allowed with the others |
| `TOON_OIDC_CLIENT_SECRET` | Client secret for `client_secret_post` and `client_secret_basic`; required with those methods, not allowed with `private_key_jwt` |
| `TOON_OIDC_REQUIRED_ACR` | Comma-separated list of allowed `acr` values in the id token; empty or absent = no acr check and no `acr_values` in the authorization request |
| `TOON_OIDC_ISS_REQUIRED` | RFC 9207: `iss` required in the callback (always `true` in production) |
| `TOON_IDP_RECHECK_SECONDS` | How often at most a session is checked again at the IdP (`grant_type=refresh_token`); default 900, `0` turns it off |

Exactly the secrets belonging to the chosen method have to be set.
The app refuses to start on a missing or superfluous secret; the
message names only the variable name, never the value.

An empty `TOON_OIDC_REQUIRED_ACR` logs a message at startup, in
`TOON_ENVIRONMENT=productie` as a warning: the authentication level then
depends entirely on the OP. The other production requirements
(`TOON_BEHIND_PROXY`, `TOON_OIDC_ISS_REQUIRED`, `TOON_BASE_URL`,
`TOON_CONTENT_BASE_URL`) stay fail-fast.

In `TOON_ENVIRONMENT=productie` the issuer is checked as well:
`TOON_OIDC_ISSUER` has to be `https` and has to name a real host. `localhost`,
anything under `.localhost`, `127.0.0.0/8` and `[::1]` are refused at startup,
because an issuer there is the dev mock, not an IdP. On ZAD the check applies
to the issuer derived from `OIDC_DISCOVERY_URL` just the same. In dev nothing
changes: the mock runs on `http://oidc.toon.localhost:8080/default`.

Whatever the environment, the app logs one INFO line at startup naming the
issuer and the client id (`OIDC configuration: issuer ..., client_id ...`), so a
wrong configuration is visible in the first lines of the log instead of only in a
failing login. No secret is ever in that line.

### On ZAD (Keycloak)

The Keycloak service of ZAD creates a confidential client with a
client secret per deployment (`private_key_jwt` cannot be set there via
self-service) and injects `OIDC_DISCOVERY_URL`, `OIDC_CLIENT_ID` and
`OIDC_CLIENT_SECRET` (without the `TOON_` prefix) into the container. The
app takes those over as long as the `TOON_OIDC_*` variable itself is not
set:

- `TOON_OIDC_ISSUER` from `OIDC_DISCOVERY_URL` without the suffix
  `/.well-known/openid-configuration` (OIDC Discovery 1.0 §4);
- `TOON_OIDC_CLIENT_ID` from `OIDC_CLIENT_ID`;
- `TOON_OIDC_CLIENT_SECRET` from `OIDC_CLIENT_SECRET`, only when
  `TOON_OIDC_CLIENT_AUTH` is a `client_secret_*` method.

In the `user-env-vars` of the ZAD project this then suffices:

```
TOON_OIDC_CLIENT_AUTH=client_secret_post
TOON_OIDC_REQUIRED_ACR=
TOON_OIDC_ISS_REQUIRED=true
```

The ZAD Keycloak (`keycloak.rijksapp.nl`, discovery verified on
2026-09-12) advertises as `token_endpoint_auth_methods_supported`
`private_key_jwt`, `client_secret_basic`, `client_secret_post`,
`tls_client_auth` and `client_secret_jwt`, and as `acr_values_supported`
`["0","1"]`. Keycloak sets `acr` to `1` after an authentication at the
first level of the flow and to `0` when an existing session is reused
without re-authentication. An eIDAS LoA such as the dev value
`http://eidas.europa.eu/LoA/substantial` never comes out of there; with
that requirement nobody can log in on ZAD. So leave
`TOON_OIDC_REQUIRED_ACR` empty on ZAD. `TOON_OIDC_REQUIRED_ACR=1` would
refuse reuse of the Keycloak SSO session and is only an option after
verification with a real id token from the project realm.

## Justfile recipes

```bash
just             # lists the available commands
just dev         # runs the backend locally with uvicorn (reload on)
just seed        # fills the running dev stack with sample content
just test        # runs the backend and CLI test suites (Testcontainers, see below)
just test-cli    # runs only the CLI tests (cli/tests)
just lint        # ruff check on backend/src, backend/tests and cli/, nldd lint on frontend/
just coverage    # the four suites with coverage
```

`just coverage` measures branch coverage and fails below 100%, the floor
in `backend/pyproject.toml`, `cli/pyproject.toml` and, per metric,
`frontend/vite.config.ts`. A path no test can reach carries an explicit
exclusion with its reason (`# pragma: no cover - ...` in Python,
`/* v8 ignore start */ ... /* v8 ignore stop */` in TypeScript; `next` is
silently ignored there). CI enforces the floors without running the
suites a second time: the CLI and frontend inside their test jobs, the
backend in `backend-coverage` over the data of its test parts, and the
CI tooling under `scripts/` (its own uv project, tests in
`scripts/tests/`) in `release-script`.

On the backend the measurement needs `concurrency = ["thread",
"greenlet"]`: SQLAlchemy's async adapter runs most of an async route body
inside a greenlet, and without that setting coverage.py does not see it
(`api/admin/` measured 58% against 82% on the same tests).

`just dev` runs the app without nginx in front of it on `localhost:8000`.
Without `TOON_CONTENT_BASE_URL` there is one host with both worlds (the app
logs a warning about that at startup); the SPA comes from
`TOON_SPA_PATH`, default `../frontend/dist` relative to `backend/`.
Use the full compose stack (`./dev/up.sh`) to test the two hosts and the
host separation.

## Testcontainers via the Podman socket

The backend tests run against a real PostgreSQL container
(testcontainers), not against an in-memory database. Testcontainers
expects a Docker daemon by default; point it at the Podman socket via
`DOCKER_HOST`. `just test` already does this for you, platform-dependent:

- **Linux**: `unix://${XDG_RUNTIME_DIR}/podman/podman.sock` (the native
  rootless Podman socket; make sure it is active, for example via
  `systemctl --user start podman.socket`).
- **macOS**: Podman runs via a light Linux VM (`podman machine`);
  there is no native Podman socket on the host. `just test` gets the path
  with `podman machine inspect` and falls back to
  `~/.local/share/containers/podman/machine/podman.sock` if that fails for
  whatever reason.

To run this separately from `just`, set `DOCKER_HOST` yourself following
the same pattern before you call `uv run pytest`:

```bash
export DOCKER_HOST="unix://$(podman machine inspect --format '{{.ConnectionInfo.PodmanSocket.Path}}')"
cd backend && uv run pytest
```

A common pitfall: if the Podman machine is not running
(`podman machine start` not executed), testcontainers fails with a
connection error that gives little hint that the socket is to blame;
check `podman machine list` first on an unexplained testcontainers
failure.
