# Publishing with Toon

This document describes the contract you use to publish a static site on
Toon: the base path contract for your build, publishing from CI with an
OIDC ID token, publishing from your own machine with `toon login`, the use
of the `publish` action, the curl fallback, and the difference
between a live version, a preview and a `_version` view. If you published
to Plak before the rename, §9 lists what to change. §10 says what feedback on
your site adds to your pages.

The CLI and the action live in this repository: `cli/` is the CLI (a uv
project of its own, installing the `toon` command),
`actions/publish/action.yml` the composite
action, `actions/feedback/action.yml` the one that reports open feedback
(§10), and `plugin/skills/toon-publish/` the Claude skill that
drives the CLI, shipped as the `toon` plugin (see `docs/skill.md`).
Until 2026-09 they sat in a separate `plak-actions` repository; a
`uses:` line that still names it points at code that no longer moves.

## 1. Concepts: live, preview, `_version`

- **Live**: the current published version of a site, reachable at
  `/{group}/{site}/...`. A `git push` to the main branch usually
  triggers a live deploy.
- **Preview**: a named temporary variant per ref (for example
  `pr-42`), reachable at `/{group}/{site}/_preview/{ref}/...`. Every
  new deploy for the same ref replaces the previous preview version
  (upsert); the previous files are removed. Previews expire 30 days
  after the last deploy by default and are purged automatically then;
  you can also tear a preview down explicitly as soon as the
  corresponding PR closes.
- **`_version`**: viewing an earlier live version without making it
  live, at `/{group}/{site}/_version/{version-id}/...`. This is an
  inspection feature for active group members (preparing a rollback), not
  a public publishing channel.

## 2. Base path contract

Toon does not serve your site from the root path of the host, but from
a path that contains the group, the site and (for previews) the ref:

- Live: `/{group}/{site}/`
- Preview: `/{group}/{site}/_preview/{ref}/`

These two paths are a contract: a workflow may build them itself, and a
change to them would be a breaking change, announced in the changelog.
The full address is the content origin of the instance followed by the
path; on the DigiGilde instance the content origin is
`https://toon.rijks.app`, so a preview of `team-aurora/website` for pull
request 42 lives at
`https://toon.rijks.app/team-aurora/website/_preview/pr-42/`. A build
that writes absolute URLs (Astro's `site`, a canonical link, `og:url`)
takes the content origin from there; after the deploy, the action's
output `url` gives the same address.

The group and the site in these paths are slugs, and those can change: a
group admin can give the group another address, and a site admin with a role
in the group the site (in the admin, on the tab "Instellingen"). Toon does not
promise lasting addresses. The old address redirects to the new one for 30
days, and after that it can come to lead to another site; see "After an
address change" at the end of §3 for what to adjust.

So your build has to know under which path it will run, so that
generated `<link>`, `<script>` and asset URLs are correct. Most build
tools support this through a "base" setting; the path differs per
environment (main deploy versus PR preview), so set it through an
environment variable that your CI step fills in.

The `toon` CLI and the `publish` action (see §3) only upload;
they do not compute or set `TOON_BASE_PATH`. Determining that path
and setting it as an environment variable is up to your own **build**
step, before you call the CLI or the action. See the workflow example in
§3 for a "Determine base path" step that does this.

### Astro example

`astro.config.mjs`:

```js
import { defineConfig } from "astro/config";

export default defineConfig({
  site: "https://toon.rijks.app",
  base: process.env.TOON_BASE_PATH ?? "/",
  trailingSlash: "always",
});
```

For hand-written links (not going through Astro's built-in asset
resolution, for example in a `Layout.astro` or `404.astro`) use
`import.meta.env.BASE_URL`, never a hardcoded absolute path:

```astro
---
// Layout.astro
const base = import.meta.env.BASE_URL;
---
<nav>
  <a href={`${base}about/`}>About us</a>
  <a href={`${base}contact/`}>Contact</a>
</nav>
```

```astro
---
// 404.astro
const base = import.meta.env.BASE_URL;
---
<p>Page not found. <a href={base}>Back to the homepage</a>.</p>
```

### Vite example

`vite.config.ts`:

```ts
import { defineConfig } from "vite";

export default defineConfig({
  base: process.env.TOON_BASE_PATH ?? "/",
});
```

With this, Vite automatically rewrites the asset URLs in the built
`index.html`; for hand-written internal links in your source code use
`import.meta.env.BASE_URL` the same way as in the Astro example.

### Shielding: what a build tool has to know

Every site is shielded from the other sites by default: the switch
"Afschermen van andere sites" (shield from other sites) on the tab
"Toegang" (access) of the site is on unless its admin turns it off. The
page then runs in a CSP sandbox with an opaque origin, `null` (the why is
in `docs/security.md`, "Shielding from other sites"). For a site built with
Astro, Vite, Vue, React or Svelte that has consequences you need to know
before you publish, because the page comes online without an error and
the browser console is what tells you which file is missing.

Toon looks for the two most common causes in the files of a version: a module
script and a web font of the site's own. When a deploy has one, and the site
is shielded and not public, `toon publish` prints a warning on stderr and
still succeeds, the deploy answer has them in `shieldingRefuses` (`modules`,
`fonts`), and the admin shows "Een deel van deze site laadt niet" on the
site's tabs "Overzicht" and "Toegang". The check reads the HTML and CSS and
does not run them. So a `fetch`, a worker, browser storage or an `import()`
inside a script file goes unnoticed, and no warning is not a promise that
every page works.

Under the shielding the browser fetches some files in CORS mode, and from
an opaque origin those requests reach Toon as `Origin: null` without the
visitor's cookie. The files of a **public** site need no cookie, and Toon
sends them with `Access-Control-Allow-Origin: *`, so they load. The files of
any other site do not get that header, and the browser refuses them:

| What, under the shielding | Public site | Any other site |
| --- | --- | --- |
| Stylesheets, images, video, `<script src>` without `type="module"`, inline scripts | Load | Load |
| A module script from your own site: `<script type="module" src>`, `<link rel="modulepreload">`, a dynamic `import()` | Loads | **Refused** |
| A web font from your own site (`@font-face` with a `url()` into your dist, including fonts bundled from `@fontsource`) | Loads | **Refused** |
| `fetch` or XHR to a file of your own site (JSON data, a search index such as Pagefind's) | Works | **Refused** |
| A Web Worker from a file of your own site (`new Worker(...)`) | **Refused**: an opaque origin may not start a worker from a URL at all | **Refused** |
| `localStorage`, `sessionStorage`, `document.cookie` | Throw a `SecurityError` | Throw a `SecurityError` |
| Scripts and fonts from cdnjs, jsDelivr, unpkg and Google Fonts (with "Externe bronnen toestaan" on) | Load: those hosts send `Access-Control-Allow-Origin: *` | Load |

So a site can work while it is public and go blank once you limit who may see
it, and a preview with an access setting of its own can differ from the live
site. A `_version` view counts as not public, whatever the site is.

In the console a refused module script looks like this:

```text
Access to script at 'https://toon.example.nl/team-aurora/docs/_astro/Menu.astro_astro_type_script_index_0_lang.D4k2x9Qa.js'
from origin 'null' has been blocked by CORS policy: No 'Access-Control-Allow-Origin'
header is present on the requested resource.
```

`from origin 'null'` is the sign: that is the shielding, not a CORS setting
you can fix in your build. On a public site the same line means that the file
is not there: Toon's own "Niet gevonden" page carries no such header.

**A non-public site and browsers that block third-party cookies.** From an
opaque origin, every file the page loads is a third-party request for the
browser, also to its own site. That is why the site cookie and the
secret-link cookie are `SameSite=None`. A browser that blocks third-party
cookies withholds them on those requests anyway. Managed workplaces often
set that block, for instance Edge under Citrix with the policy
`BlockThirdPartyCookies`. The page itself loads, since a top-level
navigation is first-party, but Toon answers every stylesheet, script and
image of a non-public site with the neutral 404. The visitor sees a white
or unstyled page, with SSO and with a secret link alike. A public site is
not affected, and neither is a single-file page with all its CSS, scripts
and images inline. Partitioned cookies (CHIPS) and the Storage Access API
do not help: Chromium gives requests from an opaque-origin document an
opaque partition key, so a partitioned cookie never matches. Two things
do. The site's admin can turn the shielding off: the page then has the
content host's origin, its files are first-party and the cookies go along
under the block, at the price below. The admin does that on the tab
"Toegang", or from the terminal:

```bash
toon site shielding team-aurora/docs --off
```

`--on` turns it back on. Or the visitors' IT can allow the
content host in the browser policy `CookiesAllowedForUrls`, with the
pattern `[*.]<content host>`.

**Astro.** A `<script>` in a component is processed by default: Astro
bundles it and emits it as `type="module"`. A small one it inlines into the
HTML, and that runs; a larger one lands in `_astro/*.js`, and on a
non-public site that is refused. So there, on one page one script can work
and the next not. Islands (`client:load`, `client:visible` and the like)
always load their component as a module and stay dead there. The HTML and
styling are complete, so the page looks right; menus, toggles and islands
do nothing.

**Vite, and so Vue, React and Svelte.** A Vite build loads its whole
application through `<script type="module" crossorigin
src="…/assets/index-….js">`. On a shielded site that is not public that one
file is refused, and a single-page app shows a blank page. A Vue app that
keeps state in `localStorage` (a theme choice, a persisted Pinia store)
stops at the first read, on a public site too.

**Pagefind, and so Starlight's built-in search.** Pagefind loads
`pagefind/pagefind.js` with a dynamic `import()`, starts
`pagefind/pagefind-worker.js` as a Web Worker, fetches its index and
compiles a WebAssembly module. On a shielded public site the worker is
refused, Pagefind goes on without it and the search answers. On any other
shielded site the import is refused already, so the search box stays empty
or answers nothing, and the console shows `Failed to fetch dynamically
imported module`. Pagefind's `noWorker: true` does not help there: the
import and the index fetch are refused just the same. With the shielding
off the search works: Toon allows WebAssembly (`'wasm-unsafe-eval'`) on
every site, and the worker gets that policy with its own response.

What you can do:

- **Keep the shielding and stay within it.** For a few small scripts in
  Astro, `<script is:inline>` leaves the script as written: a classic inline
  script that runs, but without TypeScript, imports or deduplication. Load
  a font from Google Fonts or a library from one of the CDNs above instead
  of from your dist. This does not stretch to a Vite application, unless
  the site is public.
- **Turn the shielding off** for the site on the tab "Toegang" or with
  `toon site shielding`. Module scripts, own fonts, `fetch`, workers and
  storage then work, and so does a Pagefind search. The price: your site
  shares its origin again with every other site whose shielding is off, and
  the code on your pages can reach what the visitor may see there. Do that
  only for a site whose content you trust. It is a decision for the site's
  admin.

## 3. Publishing from CI with an OIDC ID token

CI publishes without a secret ("trusted publishing"): a GitHub or
Forgejo workflow proves who it is with an OIDC ID token that the platform
itself issues (`ACTIONS_ID_TOKEN_REQUEST_URL` on GitHub,
`enable-openid-connect` on Forgejo), and Toon checks that token against the
repository linked to the site, and against the site id the workflow names.
So there is no secret to create, store or rotate.

### Linking a repository

First link the repository to the site, from the terminal or in the
admin. From the terminal, with a CLI token from `toon login`:

```bash
toon site link team-aurora/docs minbzk/website --live-branch main
```

Name the repository as `owner/repo` (GitHub) or by its URL (GitHub or
Forgejo). Left out, the CLI takes the remote `origin` of the checkout you
run it in, which is only right in the right checkout: a fork or another
project links that repository instead. Without `--live-branch` every
branch may publish live. For a GitHub repository the CLI asks your own `gh` login for the
ids and sends them along, so a private repository links without further
ado; `--no-gh` leaves the lookup to Toon, and `--repository-id` with
`--owner-id` gives the ids by hand. Exit codes as for every command: `0`
linked, `1` refused or unreachable, `2` wrong usage. It also prints the
site id, the fixed id the workflow names beside the site (below).

In the admin: **site detail, tab
Deploy** ("Publiceren vanuit GitHub of Forgejo"), button "Repository
koppelen". Fill in the provider (GitHub or Forgejo, with for Forgejo the host
from `TOON_CI_FORGEJO_HOSTS`), `eigenaar/repo` (owner/repo) and optionally
a live branch. Toon looks the repository up at the provider and stores its
numeric ids;
those stay the same across a rename, and the name follows it: the next
deploy stores the name its CI token gives, with a `site_repository_rename`
row in the audit log. A transfer to another owner changes the owner id, so
the site has to be linked again. Toon looks it up without credentials,
so it does not find a private repository; the form then asks for the two ids
("Repository-id", "Eigenaar-id"). Get them with
`gh api repos/<owner>/<repo> --jq '.id, .owner.id'` (on Forgejo:
`/api/v1/repos/<owner>/<repo>`, fields `id` and `owner.id`), or send them as
`repositoryId` and `ownerId` with the `PUT`. When the lookup fails, Toon
stores the entered ids as they are; when it does find the repository, they
must match. A wrong id links nothing else, it only refuses every deploy.
Entered ids that the provider could not confirm show as "Nog niet bevestigd"
(not confirmed yet) on the Deploy tab, until the first deploy whose token
carries both ids (or, on Forgejo 15, passes Toon's API recheck) confirms them
and corrects the name. A
private repository on a Forgejo whose tokens carry no ids (Forgejo 15) still
cannot publish: Toon confirms such a token against the Forgejo API, also
without credentials. Publishing live is allowed
only from the events `push`, `workflow_dispatch` and `schedule`; a token
without an `event_name` or with another event (`pull_request`,
`pull_request_target`, `issue_comment`, `workflow_run`, ...) never goes live,
not even without a live branch. Without a live branch any branch may publish
live; with a live branch only that one. Previews (and purging them) are
always allowed, from any event and from any branch. A site role of `admin`
can link (in the admin or with the CLI) and unlink (in the admin only),
`editor` can view the link (to set up the workflow).

### Why a workflow names the site id

A workflow names its site twice: by address (`site: team-aurora/website`)
and by its fixed id (`site-id: <site-id>`), which the Deploy tab of the site
shows and `toon site link` prints. The CLI then asks the forge for an ID
token whose audience is the admin origin followed by that id,
`https://beheer.toon.example.org/-/sites/<site-id>`, so the token is valid
for that one site only, and Toon uses it on that site or not at all.

That makes publishing a matter of consent from both sides, bound to the
site rather than to its address: the site links the repository, and the
repository names the site. An address can come to lead to another site: a
site is deleted and someone creates a new one under the same name, or a
typo in `site:` lands on somebody else's site. A workflow that names the
site id never publishes there. A token whose repository is not linked to
the site it names gets `401 CI_AUDIENCE_MISMATCH` at every address, that
site's own included, so it learns nothing about where that site is. The
repository linked to it publishes at the site's own address, and anywhere
else, or where the address leads nowhere, gets `409 SITE_MOVED` with the
site's current address. No answer names a site id. A site that is deleted
and created again has a new id, so even its own workflow has to name it
anew. The site id is no secret: it sits in the workflow for anyone
to read, and it works only for the repository the site links.

The transition: a link made before the site id existed still accepts a
workflow without one, so existing workflows keep working, unless their
repository was linked to more than one site. Then every link of that
repository requires the site id at once: one of them may be someone
else's, made from their own site to the repository (a typo of an address,
say). A link made since, or one that got another repository, requires it
too, and a workflow without `site-id` then gets `403 CI_SITE_ID_REQUIRED`.
So does a link whose site, or the group of whose site, gets another address:
otherwise the exemption would follow its site onto an address that used to be
another site's. The action and the CLI know `site-id` from this release on.
On GitHub an action pinned to an older commit ignores the input with only a
warning, and an older CLI refuses `--site-id`, so move the pin first. Once
your workflow names the site id, end the exemption with "Alleen met site-ID
publiceren" (publish only with the site id) on the Deploy tab; that cannot be
undone.

### GitHub Actions

```yaml
# .github/workflows/publish.yml
name: Publish

on:
  push:
    branches: [main]
  pull_request:
    types: [opened, synchronize, reopened, closed]

permissions:
  contents: read
  id-token: write

jobs:
  publish:
    if: github.event.action != 'closed'
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@<commit-sha>

      - name: Determine base path
        run: |
          if [ "${{ github.event_name }}" = "pull_request" ]; then
            echo "TOON_BASE_PATH=/team-aurora/website/_preview/pr-${{ github.event.pull_request.number }}/" >> "$GITHUB_ENV"
          else
            echo "TOON_BASE_PATH=/team-aurora/website/" >> "$GITHUB_ENV"
          fi

      - name: Build site
        run: |
          npm ci
          npm run build

      - name: Publish live
        if: github.event_name == 'push'
        uses: DigiGilde/toon/actions/publish@<commit-sha>
        with:
          host: https://beheer.toon.example.org
          site: team-aurora/website
          site-id: <site-id>
          dist-path: ./dist

      - name: Publish preview
        if: github.event_name == 'pull_request'
        uses: DigiGilde/toon/actions/publish@<commit-sha>
        with:
          host: https://beheer.toon.example.org
          site: team-aurora/website
          site-id: <site-id>
          dist-path: ./dist
          preview-ref: pr-${{ github.event.pull_request.number }}

  teardown:
    if: github.event_name == 'pull_request' && github.event.action == 'closed'
    runs-on: ubuntu-latest
    steps:
      - name: Remove preview
        uses: DigiGilde/toon/actions/publish@<commit-sha>
        with:
          host: https://beheer.toon.example.org
          site: team-aurora/website
          site-id: <site-id>
          preview-ref: pr-${{ github.event.pull_request.number }}
          teardown: "true"
```

The step "Determine base path" sets `TOON_BASE_PATH` before the build, so
that the build configuration (see the Astro and Vite examples above) can
read it. This is the only place where that path is determined: neither the
CLI nor the action does this for you.

`permissions: id-token: write` is mandatory: without that flag the
workflow gets no ID token and GitHub silently refuses
`ACTIONS_ID_TOKEN_REQUEST_URL`. A pull request from a fork gets no ID token
on GitHub by default; do not use `pull_request_target` there to work around
that, because then the workflow runs with the rights of the target
repository on code from the fork.

A pull request opened by a bot (dependabot, renovate, pre-commit-ci,
github-actions, or any author of type `Bot`) needs no preview, and a
Dependabot one runs like a fork, without an ID token. The action leaves
those alone, teardown included, and sets its output `skipped` to `true`;
`skip-bot-prs: "false"` turns that off. The check is the one
`RijksICTGilde/zad-actions` does, so a workflow that uses both skips the
same pull requests.

The input `host` is the admin origin of the instance (`TOON_BASE_URL`, e.g.
`https://beheer.toon.example.org`), without an `/admin` suffix, and at the
same time the start of the `aud` claim of the ID token: the action asks for
`<host>/-/sites/<site-id>` itself, or for `<host>` alone without
`site-id`. The deploy API exists only on that host; the content host
(`https://toon.example.org`) answers `/admin/...` with a neutral 404. Leave
`host` out to publish to the DigiGilde instance,
`https://beheer.toon.rijks.app`, or to whatever `TOON_HOST` in the job's
environment names.

The action's output `url` is where the deploy can be seen, for a later step
of your own. The log of the publish step ends with
`Published: <url> (version <id>)`, and where the runner offers a step
summary (`GITHUB_STEP_SUMMARY`; on Forgejo only when both runner and server
support it) the action writes the same there, or the removal on teardown.

#### The preview in the pull request

Two optional inputs report a deploy back to GitHub (not to Forgejo, where
the action refuses them before it publishes):

- `environment: preview` records the deploy as a deployment in the GitHub
  environment `preview`, with its URL, so the pull request shows a "View
  deployment" button. Each pull request keeps its own deployment; teardown
  marks it inactive. Needs `deployments: write`.
- `comment-on-pr: "true"` puts the link in a comment on the pull request, updated
  on every push and marked removed on teardown. The comment opens with a
  heading that names the preview and the site, and says who can see the
  deploy and whether opening it needs a sign-in. Needs
  `pull-requests: write`.

```yaml
permissions:
  contents: read
  id-token: write
  deployments: write
  pull-requests: write

# ...
      - name: Publish preview
        if: github.event_name == 'pull_request'
        uses: DigiGilde/toon/actions/publish@<commit-sha>
        with:
          site: team-aurora/website
          site-id: <site-id>
          dist-path: ./dist
          preview-ref: pr-${{ github.event.pull_request.number }}
          environment: preview
          comment-on-pr: "true"
```

Give the teardown step the same `environment` and `comment-on-pr`. Both use the
workflow's own `GITHUB_TOKEN`; pass another one through `github-token` if
needed. A pull request from a fork gets a read-only token, so there these
two cannot write, just as the deploy itself gets no ID token. The action only
updates a comment written by a bot or by the account behind the token, so a
comment from anyone else that starts with the same heading stays as it is.

**Keep to the workflow's own token where you can.** What `GITHUB_TOKEN` writes
[starts no other workflow](https://docs.github.com/en/actions/concepts/security/github_token),
while a comment or a deployment written with a personal or app token does.
Before you pass one, check which workflows in the repository run on
`issue_comment`, `deployment` or `deployment_status`, and give the token access
to this repository only.

### Forgejo Actions

```yaml
# .forgejo/workflows/publish.yml
name: Publish

on:
  push:
    branches: [main]
  pull_request:
    types: [opened, synchronize, reopened, closed]

permissions:
  contents: read
  id-token: write

jobs:
  publish:
    if: github.event.action != 'closed'
    runs-on: docker # the runner label of this Forgejo instance
    enable-openid-connect: true
    steps:
      - uses: actions/checkout@<commit-sha>

      - name: Determine base path
        run: |
          if [ "${{ github.event_name }}" = "pull_request" ]; then
            echo "TOON_BASE_PATH=/team-aurora/website/_preview/pr-${{ github.event.pull_request.number }}/" >> "$GITHUB_ENV"
          else
            echo "TOON_BASE_PATH=/team-aurora/website/" >> "$GITHUB_ENV"
          fi

      - name: Build site
        run: |
          npm ci
          npm run build

      - name: Publish live
        if: github.event_name == 'push'
        uses: https://github.com/DigiGilde/toon/actions/publish@<commit-sha>
        with:
          host: https://beheer.toon.example.org
          site: team-aurora/website
          site-id: <site-id>
          dist-path: ./dist

      - name: Publish preview
        if: github.event_name == 'pull_request'
        uses: https://github.com/DigiGilde/toon/actions/publish@<commit-sha>
        with:
          host: https://beheer.toon.example.org
          site: team-aurora/website
          site-id: <site-id>
          dist-path: ./dist
          preview-ref: pr-${{ github.event.pull_request.number }}

  teardown:
    if: github.event_name == 'pull_request' && github.event.action == 'closed'
    runs-on: docker # the runner label of this Forgejo instance
    enable-openid-connect: true
    steps:
      - name: Remove preview
        uses: https://github.com/DigiGilde/toon/actions/publish@<commit-sha>
        with:
          host: https://beheer.toon.example.org
          site: team-aurora/website
          site-id: <site-id>
          preview-ref: pr-${{ github.event.pull_request.number }}
          teardown: "true"
```

`enable-openid-connect: true` on the job is the Forgejo equivalent of
`permissions: id-token: write`. Always pin the action to a commit SHA, not
to a tag or branch (supply chain requirement, see `docs/security.md`); on
Forgejo Actions you use the full URL,
`https://github.com/DigiGilde/toon/actions/publish@<commit-sha>`, because
Forgejo resolves a short `uses:` against its own `DEFAULT_ACTIONS_URL`, which
is `https://data.forgejo.org`, not GitHub.

#### What is proven, and what is not

The GitHub form is documented and supported. GitHub's workflow syntax
documents an action in a subdirectory of a repository as
`{owner}/{repo}/{path}@{ref}`, so `DigiGilde/toon/actions/publish@<commit-sha>`
is the ordinary spelling and needs nothing special.

The Forgejo form is **not proven yet**. Forgejo's Actions documentation shows
a `uses:` with a full URL, and it shows a path inside a repository for
*reusable workflows*
(`some-org/some-repo/.forgejo/workflows/reusable.yml@main`), but it does not
document a subdirectory path for an *action*. Whether
`https://github.com/DigiGilde/toon/actions/publish@<commit-sha>` resolves is
therefore a question for a real Forgejo runner, not for this document.

One smoke test settles it. On a Forgejo instance with a runner and OIDC
enabled, in a repository linked to a site, add this workflow and start it by
hand:

```yaml
# .forgejo/workflows/toon-smoke-test.yml
name: Toon smoke test

on: [workflow_dispatch]

jobs:
  smoke-test:
    runs-on: docker # the runner label of this Forgejo instance
    enable-openid-connect: true
    steps:
      - name: Remove a preview that does not exist
        uses: https://github.com/DigiGilde/toon/actions/publish@<commit-sha>
        with:
          host: https://beheer.toon.example.org
          site: team-aurora/website
          site-id: <site-id>
          preview-ref: smoke-test
          teardown: "true"
```

Teardown of an unknown ref is a `204` (§4), so this touches nothing. A green
run proves the whole chain: Forgejo resolved the action from a subdirectory,
the composite steps ran, and the ID token was accepted. A run that fails while
fetching the action, before any step output appears, is the answer that the
subdirectory path does not work; a run that fails inside a step is a different
problem (OIDC, linking) and says nothing about the path.

If it does not work, the fallback is to publish the action as its own small
repository again, with `action.yml` in its root and a copy of `cli/`, generated from
this repository so the two cannot drift, and to point Forgejo users at
`https://github.com/DigiGilde/toon-actions@<commit-sha>`. The GitHub form in this
document stays as it is either way.

Some Forgejo instances (for example code.overheid.nl, version 15) send
no `repository_id` claim in the ID token; Toon then matches on
`owner/repo` and checks again on every deploy through the Forgejo API that
that name still belongs to the linked ids (see `docs/security.md`).

### Maintaining the action

`actions/publish/action.yml` installs uv with `astral-sh/setup-uv`, on the
same commit SHA as `actions/feedback/action.yml` and
`.github/actions/setup-uv/action.yml` (for the CI) use, so the repository has
one uv installer to bump. It replaces a hand-rolled step that fetched
`https://astral.sh/uv/<version>/install.sh` on every run and checked a pinned
`UV_INSTALLER_SHA256` against it. The action verifies the download itself and
reuses the runner's tool cache.

The SHA also decides the version of uv: `version: latest-known` is the newest
uv in the checksum table inside that commit of `setup-uv`, and
`require-checksums` refuses any other. A newer uv arrives when Dependabot bumps
`setup-uv`, in the weekly `tooling` pull request, which covers both actions and
the CI together (`.github/dependabot.yml`).

Caching is off (`enable-cache: 'false'`) and every `uv run` has `--no-dev`, so
the job installs only the packages the CLI needs. `cli/uv.lock` pins those, and
`cli/pyproject.toml` pins `uv_build`, which builds the CLI and has no
dependencies of its own.

This is a nested `uses:` inside a composite action, so the commit SHA is the
pin that matters (`docs/security.md`); `cli/tests/test_cli.py` and
`cli/tests/test_feedback_issue.py` fail on a `uses:` in either action that is
not a 40-character SHA.

**On Forgejo** the runner has to be able to fetch `astral-sh/setup-uv` from
GitHub. Forgejo resolves a short `uses:` against its own
`DEFAULT_ACTIONS_URL` (`https://data.forgejo.org`), and a nested `uses:`
cannot be written as a full URL without breaking the action on GitHub, so the
instance has to point `DEFAULT_ACTIONS_URL` at GitHub or mirror
`astral-sh/setup-uv` under that name. A runner image that already carries
`uv` on `PATH` does not help: setup-uv looks in the Actions tool cache, not on
`PATH`, and downloads uv from github.com when it does not find it there.
Where that reachability is missing, leave the action alone on Forgejo and call
the CLI straight from the workflow (§6): that needs nothing but `uv` on the
runner.

### Outside the action: the curl fallback or the CLI with a CLI token

The action is a thin layer around the HTTP contract in §4. Outside CI, or
without the action, you publish with a CLI token from `toon login` (§6)
instead of an ID token: for the deploy API those two kinds of token are
interchangeable, `Authorization: Bearer <token>`.

In CI the CLI asks for the ID token itself, as the action does; give it
the site id with `--site-id` or `TOON_SITE_ID`, the CLI's side of the
action's `site-id`. With a session or `TOON_ACCESS_TOKEN` the site id binds
nothing, and the CLI warns that it ignores it.

If you publish an archive instead of a dist directory, and the site sits
inside it in a subdirectory next to other files, you point at that directory
with `--base-path dist` (action input `base-path`). Without that flag Toon
refuses the deploy and the CLI prints the `index.html` paths it found, with
the flag that resolves it; see §4 under "Payload".

**Do not capture the CLI's stdout in CI.** In CI the CLI writes an
`::add-mask::` workflow command there, which is how the runner learns to hide
the ID token in the rest of the log. A runner only reads that command from
its own stdout, so `token=$(toon publish ...)`, `| tee` or a wrapper script
takes the line away: the token is then not masked, and it sits in whatever
captured it. The CLI skips the line when stdout is a plain file (`> log.txt`),
because the runner would not have read it there anyway, but a pipe is
indistinguishable from the runner's own. Read the version id with
`--output-file` instead, which is what the action does.

### After an address change

When a group or a site gets another address (§2), every path under it
changes at once: the site, its previews and the secret links to it. The old
address keeps redirecting to the new one through day 30 after the change,
until midnight Amsterdam time, but only for visitors who may see the site;
anyone else gets the answer they got before. After that the old address
answers 404, and once the nightly cleanup has run another group or site can
take it, so an old link can then lead to somebody else's content. An admin
of the group can give an old site address to another site of the group
sooner, which ends its redirect at once. Google
advises keeping the redirects of a site move for at least a year: for a
public site, 30 days is short. Until the redirect has ended you can change
back; the admin lists the old addresses that still redirect, and so does the
API (`previousSlugs` on a group and a site).

What you adjust yourself:

- **Your workflow.** Publishing under the old address stops at once: the API
  knows the current slug only. Change `site:` (action) or `--site` (CLI) to
  the new `group/site`, and add `site-id` (action) or `--site-id` (CLI) if it
  is not there yet: a link that still took a workflow without the site id
  requires it from the change on. A workflow that names the site id but still
  has the old `site:` gets `409 SITE_MOVED`, whose `detail` names the new
  address; one without a site id gets `403 CI_REPOSITORY_NOT_TRUSTED` at the
  old address, or `403 CI_SITE_ID_REQUIRED` once someone else has claimed it
  and linked the same repository.
- **The base path.** The base path your build derives from the address (§2)
  changes with it. Publish the site again before the redirect ends: until
  then stylesheets and scripts still load through the old address, after
  that they do not, and whoever claims the old address could then serve a
  script there that runs on your site.
- **Absolute addresses in your site**, such as `canonical`, `og:url`, a
  sitemap or a fixed path: publish again with the new address.
- **Shared secret links.** A link with the old address keeps working through
  the redirect until its end date. After that, replace the address in the
  link with the new one; everything after `?key=` stays the same.
- **Visitors of a restricted site** may have to sign in once more: their
  browser keeps its session with the old path.

## 4. Curl fallback (bare HTTP contract)

The action and the CLI are a convenience, not a requirement. The underlying
HTTP contract is and remains directly usable, and is at the same time the
interface description for your own tooling.

Addressing is on slugs (group, site, ref), never on UUIDs.
Addresses are slugs and can change; the API knows only the current one, an
old slug answers as one that never existed (§3, "After an address change"). The
endpoints live on the admin origin (`TOON_BASE_URL`); on the content host
`/admin` does not exist. `${TOON_TOKEN}` below is one of two things: a
CI ID token (§3), or a CLI token from `toon login` (§6). Besides these two
endpoints and the CLI session endpoints, a CLI token reaches only the admin
routes that `docs/design.md` §7.8 lists. Every other route refuses a Bearer
token.

`--fail-with-body` (curl 7.76 or newer) makes a refused request exit
non-zero and still prints Toon's explanation. Without it curl exits 0, and a
workflow goes green while nothing was published.

A GitHub workflow that requests the ID token itself, outside the action,
bound to the site by its id (§3, "Why a workflow names the site id"):

```bash
id_token=$(curl -sS --fail-with-body -H "Authorization: bearer $ACTIONS_ID_TOKEN_REQUEST_TOKEN" \
    "$ACTIONS_ID_TOKEN_REQUEST_URL&audience=https://beheer.toon.example.org/-/sites/<site-id>" \
    | jq -r .value)

curl -sS --fail-with-body -X POST \
    -H "Authorization: Bearer ${id_token}" \
    -F "file=@dist.zip" \
    "https://beheer.toon.example.org/-/api/v1/sites/${GROUP}/${SITE}/deploys"
```

That does require `permissions: id-token: write` on the job (§3); without
those rights `ACTIONS_ID_TOKEN_REQUEST_URL` and
`ACTIONS_ID_TOKEN_REQUEST_TOKEN` do not exist in the step's environment.
The audience is exact: the id in lowercase, as the Deploy tab shows it, and
nothing after it, not even a slash. A link from before the site id also
accepts `audience=https://beheer.toon.example.org` alone, until it requires
the site id.

### Live deploy

```bash
curl -sS --fail-with-body -X POST \
    -H "Authorization: Bearer ${TOON_TOKEN}" \
    -F "file=@dist.zip" \
    "https://beheer.toon.example.org/-/api/v1/sites/${GROUP}/${SITE}/deploys"
```

Success: `201` with JSON body
`{"versionId": "<uuid>", "url": "<url>", "access": {"base": "<base>", "keys": <bool>, "invitees": <bool>}}`;
`url` is where the deploy can be seen, the live site here and
`.../_preview/<ref>/` for a preview. `access` is who may see it: the
preview's own access when it has one, else the site's.

### Preview deploy

Add the form field `preview` with the ref:

```bash
curl -sS --fail-with-body -X POST \
    -H "Authorization: Bearer ${TOON_TOKEN}" \
    -F "file=@dist.zip" \
    -F "preview=pr-42" \
    "https://beheer.toon.example.org/-/api/v1/sites/${GROUP}/${SITE}/deploys"
```

A second deploy for the same ref replaces the previous preview version
(upsert); this is idempotent per ref, not per call.

### Purging a preview (teardown)

```bash
curl -sS --fail-with-body -X DELETE \
    -H "Authorization: Bearer ${TOON_TOKEN}" \
    "https://beheer.toon.example.org/-/api/v1/sites/${GROUP}/${SITE}/previews/pr-42"
```

Success: `204`, also if the preview no longer exists (idempotent).

### Payload

One multipart file field `file`. Toon accepts two forms:

- **a single `.html` file**: that becomes the `index.html` of your site,
  whatever the file itself is called;
- **an archive**: `.zip`, `.tar.gz` or `.tgz`, with your built site inside.

The root of the archive is the root of your site: the `index.html` that
sits in the root of the archive ends up at `/{group}/{site}/`. That
`index.html` is mandatory, and the name is case sensitive: `Index.html`
does not count. That last one is the pitfall that goes unnoticed on a Mac
and produces a 404 on the server, so a bundle with only `Index.html` is
refused with a message that says so.

#### Enclosing directories are stripped

If in Finder or Explorer you compress the `dist` directory itself, instead
of its contents, then everything in the archive sits under `dist/`. If the
root contains exactly that one directory and nothing else, Toon strips it:
`dist/index.html` simply ends up at `/{group}/{site}/`. That repeats
as long as the root contains exactly one directory, so an archive with only
`mijnproject/build/dist/index.html` in it lands correctly too. Stripping
never loses a file: by definition there is nothing next to it.

#### Metadata from your operating system does not count

A zip you make with a right-click in Finder contains, next to your
directory, also `__MACOSX/`, with per file an AppleDouble copy starting
with `._`, and often a `.DS_Store`. Toon ignores those three entirely: they
do not stop the stripping, they are not proposed as an index and they do
not end up on your site. A Finder zip of your `dist` directory therefore
works without you having to set anything.

If after that ignoring nothing publishable is left in the archive, then
`422` follows with code `EMPTY_ARCHIVE`, the text saying that it contained
only metadata.

#### Secrets are refused, not silently published

A `.git` directory or a `.env` file in the bundle produces `422` with code
`SECRET_FILE`. Nothing is published. That is not a general ban on
dot files: `.well-known/` and `.gitignore` are fine.

The reason is that both come along by themselves as soon as you zip the
whole project directory instead of the built site. `.env` often contains a
secret, sometimes a CLI token with which someone else can publish to this
or another site on your behalf. And the serving side does not stop dot
files: what is in the bundle can be requested.

What you do: publish the directory with the built site, usually `dist` or
`build`. If that sits in the zip next to your project directory, send it
along as `basePath`; everything outside that path then does not count, so
a `.git` next to it does not stop the publication.

#### If something sits next to it, Toon does not choose

If something sits next to that directory in the root (a second directory,
or a loose file such as `LEESMIJ.md`), the stripping stops there. If there
is then no `index.html` in the root, the deploy is refused with `422`
and code `NO_INDEX`. Nothing is published: no version, no files.

Toon deliberately does not pick the shortest or deepest `index.html`
itself: that would silently leave out files you thought you were
publishing. Instead it makes a proposal. Next to the message, the error
response carries the field `indexCandidates`, with the `index.html` paths
found, shortest first and at most five:

```json
{
  "type": "about:blank",
  "title": "Unprocessable input",
  "status": 422,
  "detail": "No index.html in the root of the bundle. The nearest one sits at 'dist/index.html'. Publish the directory 'dist' itself, or send along the base path field with the value 'dist'",
  "code": "NO_INDEX",
  "indexCandidates": ["dist/index.html"]
}
```

#### The field `basePath`

With the optional form field `basePath` you confirm that proposal: that
directory inside the archive becomes the root of the site, and everything
next to it is not published.

```bash
curl -sS --fail-with-body -X POST \
    -H "Authorization: Bearer ${TOON_TOKEN}" \
    -F "file=@mijnproject.zip" \
    -F "basePath=dist" \
    "https://beheer.toon.example.org/-/api/v1/sites/${GROUP}/${SITE}/deploys"
```

With the CLI that is `--base-path dist`, with the action the input
`base-path`.

The path is relative to the root **after** the stripping, exactly like the
paths in `indexCandidates`: if everything sat under `mijnproject/`, then the
base path is `dist`. The spelling you see in your own zip
(`mijnproject/dist`) works just as well, and so does a `basePath` that the
stripping has already removed: a bundle with only `dist/index.html` in it
goes through fine with `basePath=dist`. That way a fixed
`base-path: dist` in a workflow keeps working, even if there is a
`LEESMIJ.md` next to your `dist` one time and not the next.

Beyond that it has to be an existing directory in the archive with an
`index.html` in it, and it has to pass the same path validation as any other
path (relative, no `..`, no reserved segments, no null bytes).
If it does not check out, a `422` follows; there is no silent fallback to
another root.

Limits (defaults, configurable per environment): request body at most
100 MiB, 50 MiB per unpacked file, 200 MiB unpacked cumulative, 1000
files, directory depth 10. Those limits apply to the paths as they are in
the archive, so an enclosing directory counts towards the directory depth.
What falls outside the `basePath` and is therefore not published does not
count towards the directory depth, the size and those 1000 files: a deep
`node_modules` next to your `dist` does not stop the deploy.

Two limits do apply to the whole archive, including what you do not
publish. The number of entries: fifty times the file limit, so
50,000 by default, because every entry Toon walks past costs time. And
with a `.tar.gz` the unpacked size of all members together: a tar has
no index, so to get to the next header everything in between has to be
decompressed. A `.zip` does have that index and there counts only
what is published. In both cases the code is `TOO_MANY_FILES`
and `TOTAL_TOO_LARGE` respectively, and `detail` says whether it is about the
site or about the archive. If you run into the 1000 files of the site, then
that response carries `indexCandidates` too: a zipped project directory with
a `node_modules` in it comes out here first, and then `basePath` is the
solution.

The check on unsafe paths applies to every entry in the archive,
published or not. So does a fixed limit on the length of a path: at most
1024 bytes (UTF-8), or `422` with `PATH_TOO_LONG`.

A `.tar.gz` has a few limits of its own on what sits around the files. A
sparse file is refused (`422`, `SPECIAL_FILE`). The headers of one entry may
hold at most 64 KiB and 64 pax records, with at most 8 extension headers in
front of it, or `422` with `INVALID_ARCHIVE` (naming the entry where it can).
Extended attributes, which `tar` on a Mac writes along with every file that
has them, are skipped: they do not count towards the 64 KiB, but each one
does count as a record, twice. Over the whole archive, the headers Toon reads
may hold 2 KiB for every entry the archive may hold, and the extended
attributes and other skipped header data no more than the unpacked size of
the archive (`413`, `TOTAL_TOO_LARGE`). An entry whose size does not match
its data is refused with `INVALID_ARCHIVE`.

Beyond the one bundle, the site itself has a ceiling: every version of it
together may occupy at most 500 MiB by default. A deploy that would cross it is
refused with a `413` and the code `SITE_QUOTA_EXCEEDED`, naming what the site
uses now and what this version would add. Every night Toon removes the live
versions older than the current one and the ones before it that the site
keeps: five by default (the platform administrator sets that default with
`TOON_LIVE_VERSIONS_KEPT`), or the site's own number, which a site admin sets
on the site's Versions tab.
So the room usually comes back on its own the next day. Removing previews you no longer
need frees it at once; your platform administrator can also raise the
ceiling.

If the volume itself has no room for your deploy, it answers `503` with
`STORAGE_UNAVAILABLE`: before the body is read when the declared size does
not fit, or midway through the upload or the unpacking, in which case nothing
of it is kept. Nothing is wrong with your request then: try again later.

### Error contract

Errors come back as `application/problem+json`
(`{type, title, status, detail}`), supplemented with a `code` field with a
stable reason code (e.g. `TOKEN_INVALID`, `CI_REPOSITORY_NOT_TRUSTED`,
`PREVIEW_REF_INVALID`, `BODY_TOO_LARGE`):

| Status | Meaning |
|---|---|
| 401 | No CLI token, or an invalid, expired or revoked one (`TOKEN_INVALID`), or a CI token that does not check out: unknown issuer (`CI_ISSUER_UNKNOWN`), not a valid JWT, wrong algorithm or invalid claims (`CI_TOKEN_INVALID`), or an `aud` that is neither exactly `TOON_BASE_URL` nor exactly `TOON_BASE_URL/-/sites/<site-id>`, or that names a site the repository is not linked to, at any address (`CI_AUDIENCE_MISMATCH`) |
| 403 | The repository of the CI token is not (or no longer) linked to a site at this address, whether or not there is one (`CI_REPOSITORY_NOT_TRUSTED`), the CI token names no site id while the link of this site requires one (`CI_SITE_ID_REQUIRED`), or a live deploy from an event other than `push`, `workflow_dispatch` or `schedule`, or outside the configured live branch (`CI_BRANCH_NOT_ALLOWED`) |
| 404 | Unknown group or site, an old address after a change of address included: the API follows no old slug (teardown of an unknown preview ref simply gives `204`); a CI token gets the 403, or, bound to a site, the 409 or the 401 instead |
| 409 | The CI token names a site that is not at this address, and its repository is linked to that site (`SITE_MOVED`): `detail` names that site's current address, so fix `site:`. Elsewhere in the admin API: a conflict such as `SLUG_EXISTS`, which also covers a slug that was recently the address of another group or site |
| 413 | Limit exceeded |
| 422 | Invalid archive, no `index.html` in the root, invalid `basePath`, invalid preview ref or invalid input |
| 429 | Rate limit; the response contains `Retry-After` |
| 503 | The CI provider is unreachable for fetching keys, or for confirming the repository again (with Forgejo without repository ids) (`CI_PROVIDER_UNREACHABLE`) |

The reason codes that are about the root of your bundle:

| Code | Status | Meaning |
|---|---|---|
| `NO_INDEX` | 422 | After the stripping there is no `index.html` in the root. `indexCandidates` carries the index paths found, shortest first; `detail` names the shortest path and what you should do |
| `BASE_PATH_INVALID` | 422 | The `basePath` sent along does not pass the path validation (absolute, `..`, reserved segment, null byte, empty, too deep or too long) |
| `BASE_PATH_UNKNOWN` | 422 | The `basePath` is not a directory in the archive, or points at a file. `detail` names what you do not see: a directory that differs only in capitalisation, or the enclosing directory that was already stripped |
| `BASE_PATH_WITHOUT_INDEX` | 422 | The directory exists, but contains no `index.html` (or no files at all) |

A candidate from `indexCandidates` without a `/` in it is already in the
root of the bundle. There is then no directory to send back as `basePath`:
the recovery action is to leave that field out, and `detail` says so too.

A refused deploy leaves nothing behind: no version, no files and
no half upload. The live site stays as it was.

## 5. Limitations

- **Reserved segments in your dist**: a directory or file `_preview`
  or `_version` in the root of your site
  is refused at ingest with a clear error message. These names
  belong to the platform (see §4 of the design spec) and can therefore not be
  part of your published file tree. This is about the root
  after the stripping and after your `basePath`: an archive `site/_preview/...`
  with `site/index.html` next to it is refused, because `_preview` then
  ends up in the root. If your enclosing directory is itself called `_preview`
  and gets stripped, there is no problem: what lands in the root
  is the contents, not the name.
- **External sources are on unless you turn them off**: scripts and styles
  from cdnjs, jsDelivr and unpkg, scripts from the Tailwind CDN
  (`https://cdn.tailwindcss.com`) and fonts from Google Fonts are allowed,
  so that a page which pulls Chart.js, Tailwind or the web components of a
  design system from a CDN simply works. On the tab "Toegang" (access)
  of the site you turn "Externe bronnen toestaan" (allow external sources)
  off; that is the safer choice for a confidential page, because then the
  page fetches nothing from outside and nobody outside sees who is viewing
  it. Blocked in both positions: fetching data from or sending it to other
  hosts (`connect-src` stays `'self'`), images from elsewhere, an iframe
  around the page, and a form that posts somewhere else. What you know for
  sure you bundle into your dist; that needs no external source and lets
  nobody watch along (with the shielding on, mind what §2 says about
  module scripts and fonts from your dist).
- **Shielding from other sites is on unless you turn it off**: browser
  storage throws, and on a site that is not public module scripts, web
  fonts and `fetch` from your own site are refused, which a build from
  Astro or Vite (Vue, React, Svelte) runs into straight away. What breaks,
  how it shows and what to do is in §2, "Shielding: what a build tool has
  to know".
- **No service workers**: Toon refuses the script of a service worker on
  every site, with the shielding on or off, so registering one fails and a
  PWA plugin brings no offline support. A service worker would see every
  navigation under its path before Toon does, a secret link in the address
  included. One that your site registered before this change stays installed
  in your visitors' browsers and keeps answering: a failed update does not
  remove a registration that already has a worker. If your site used one,
  publish code that unregisters it (`navigator.serviceWorker.getRegistrations()`
  and `unregister()` on each), with the shielding off for that release: a
  shielded page cannot reach the service worker API.
- **The query parameter `key` belongs to Toon**: when a `key` value starts
  like a secret link (eight letters or digits and a dot), Toon takes every
  `key` out of the address before the page loads;
  on a page the visitor may see, it does the same for a value of exactly
  eight letters or digits (a link shared without its code). Do not use `key`
  as a query parameter of your own site.
- **Feedback adds a script to your pages, once you turn it on**: with
  "Feedback toestaan" (allow feedback) on the site's "Feedback" tab, Toon
  adds its feedback button to the HTML pages of your previews as it serves
  them, and with "Ook op de live site" (on the live site too) to those of
  your live site. A page a visitor opens there is then never cached and goes
  out uncompressed. What Toon adds, and what it leaves alone, is in §10.
- **Absolute base under `_version`**: if your site was built with an
  absolute base (for example hardcoded `https://example.org/path/`), then
  that absolute base inside a `_version/{version-id}/` view still
  points at the live assets, not at the old version being viewed. A site
  that uses relative or environment-dependent base URLs (as in
  the examples above) does show exactly the version being viewed under
  `_version`. `_version` is an inspection feature for group members, not a
  guarantee of a pixel-perfect rendering of every build configuration.

## 6. Publishing from your own machine with `toon login`

Outside CI (or while trying out a workflow) you publish with a
CLI token instead of a CI ID token. `toon login` fetches such a token through
the OAuth 2.0 Device Authorization Grant (RFC 8628), without you ever
entering a password or client secret yourself:

```bash
uv tool install "git+https://github.com/DigiGilde/toon@beta#subdirectory=cli"
toon login
```

Every command finds its host in this order: `--host`, `TOON_HOST`, the
host you last logged in to, and otherwise the DigiGilde instance,
`https://beheer.toon.rijks.app`. For another instance, log in once with
`toon login --host <admin origin>`; the commands below then need no
`--host` either.

`beta` is the default branch, so this installs the latest and
`uv tool upgrade toon` follows it. Pin to a version tag instead once one
exists; `README.md` carries both forms. The repository is public, so the
install needs no credentials. From a
checkout of this repository the same command runs without installing
anything:
`uv run --project cli toon login`, and so for every command below.

The CLI shows a code (`ABCD-EFGH`) and an address in the admin
(`/cli-link`); open that address (the CLI tries this automatically), check
that the code matches what your terminal shows and that the account at the top
is yours, and click "Koppelen" (link). If the request comes from a network
other than the one your browser is on now, the page warns about that
separately. Only continue if you started `toon login` yourself just now: if
you were sent this link or code by somebody else, click "Weigeren" (refuse).
Linking requires an admin session no older than fifteen minutes; if your
session is older, the admin sends you past the login again first.

After linking, the CLI stores the access token (`tooncli_...`, valid for an
hour) and the refresh token (`toonclr_...`) itself; they refresh each other
without you having to link again. A linked session ends twelve hours after
the linking, so you run `toon login` once per working day. It acts with
exactly the roles of the member who linked. For publishing that runs
unattended, use CI (§3).

```bash
toon publish ./dist --site team-aurora/website --preview pr-42
```

Leave `--preview` out for a live deploy. You purge a preview with the
subcommand `preview-remove`:

```bash
toon preview-remove pr-42 --site team-aurora/website
```

### Windows: when `toon.exe` is blocked

Smart App Control blocks a program that has no signature and that
Microsoft does not know. uv itself is signed (from 0.12.12), but it makes
`toon.exe` on your own machine, so that file never is, and the Python that
uv downloads may be unsigned too. The block comes and goes, and reads "An
Application Control policy has blocked this file" or `os error 4551`.

Leave Smart App Control on. A small script, `toon.cmd`, can take the place
of `toon.exe` and start the CLI on the Python from python.org, which is
signed. You keep typing `toon`. Install that Python with its install
manager:

```powershell
winget install 9NQ7512CXL7T -e
```

Then, in a new PowerShell window:

```powershell
py install 3.14
uv tool uninstall toon
uv venv --clear --python 3.14 --no-managed-python "$env:LOCALAPPDATA\toon-cli"
uv pip install --refresh-package toon --python "$env:LOCALAPPDATA\toon-cli" "toon @ git+https://github.com/DigiGilde/toon@beta#subdirectory=cli"
New-Item -ItemType Directory -Force "$(uv tool dir --bin)" | Out-Null
Set-Content "$(uv tool dir --bin)\toon.cmd" '@"%LOCALAPPDATA%\toon-cli\Scripts\python.exe" -P -m toon_cli %*'
```

The uninstall reports an error when uv had no Toon, which does no harm.
`toon --version` now answers `toon-cli` and a version, in PowerShell and in
the Command Prompt. If Windows does not know `toon`, run
`uv tool update-shell` and open a new window. In Git Bash the command is
`toon.cmd`.

- **Updating**: run the same commands again. `uv tool upgrade toon` does
  not know this install, and `uv tool install` would bring `toon.exe` back.
- **Pinning a release**: put its tag in the place of `beta`.
- **A value with `&`, `|`, `<`, `>`, `^` or `%` in it**, such as a title:
  Windows reads those characters itself when it starts a `.cmd`. Use
  `& "$env:LOCALAPPDATA\toon-cli\Scripts\python.exe" -P -m toon_cli`
  for that command.
- **What Windows blocked**: event 3077 in its log names the file.

```powershell
Get-WinEvent -MaxEvents 5 -FilterHashtable @{LogName='Microsoft-Windows-CodeIntegrity/Operational'; Id=3077} | Format-List TimeCreated, Message
```

You can also do without a program on your machine: upload the site in the
admin, or publish from CI (§3). Why Toon has no signed program of its own
is in `docs/tdr/0025-no-signed-windows-program.md`.

### Creating a group or a site

A site has to exist before you can publish to it. With the CLI token you can
create both a group and a site from the terminal; you become admin of what
you create, exactly as in the admin. Deleting and managing members stay in
the admin: the CLI token is refused there.

```bash
toon group create team-aurora --name "Team Aurora"
toon site create team-aurora/docs --title "Documentation" --access sso
```

Any active member may create a group; a site needs group role `editor`
or `admin` in that group. The access flags are all optional:

| Flag | Meaning |
|---|---|
| `--access {public,sso,site_team,nobody}` | the base: anyone, anyone signed in with SSO Rijk, the members of the site and its group, or nobody except through the two exceptions below |
| `--secret-links` / `--no-secret-links` | whether a valid secret link lets anyone in, without signing in |
| `--invitees` / `--no-invitees` | whether invitees get in after signing in |

On a group they set the default access that new sites in that group start
with; left out, a group starts on `site_team` without exceptions. On a site
every flag you leave out follows the group's default access, so
`--secret-links` alone keeps the group's base and invitee setting and turns
secret links on. The CLI sends only the flags you gave; the server fills in
the rest.

The CLI prints what it created and the access it ended up with. When that is
not public, it says who can see it and where to change it:

```text
$ toon site create team/docs --title Docs --secret-links
Created site 'team/docs' (Docs). You are its admin.
Access: nobody (nobody by default), secret links on, invitees off.
Who can see it: anyone with a secret link.
Change it at: https://beheer.toon.example.org/team/docs/access
Publish to it with: toon publish <dist> --host https://beheer.toon.example.org --site team/docs
```

```text
$ toon group create team --name Team
Created group 'team' (Team). You are its admin.
Default access for new sites: site_team (members of the site and its group), secret links off, invitees off.
Who can see it: members of the site and its group.
Change it at: https://beheer.toon.example.org/team/-/settings
```

Per member at most 20 new groups, sites and addresses together per hour,
through the admin and the CLI together (a change of address in the admin
counts too); over that the server answers 429 and the CLI prints the reason. Exit codes are those of every other command: `0`
created, `1` refused or unreachable (the server's reason on stderr, for
instance an existing slug or a role that is too narrow), `2` wrong usage or
no session.

The CI ID token from a workflow cannot create anything: it is bound to the
one site whose repository is linked.

Your linked sessions are in the admin under the account menu,
"Gekoppelde sessies" (linked sessions, `/-/sessions`): name, when linked,
last used and when the session expires, with a button to revoke one. One
machine can hold several, and the name in a row is the one the client
program gave itself. Revoking takes effect immediately and retroactively:
whoever used that session has to do `toon login` again afterwards. You reach
the same from the machine itself with `toon logout`. That also works when the
access token has already expired: the CLI then sends the (expired) access
token or the refresh token
along (`DELETE /-/api/v1/cli/session`, with
`Authorization: Bearer tooncli_...` or a body
`{"refreshToken": "toonclr_..."}`). The response is always `204`, also for
an unknown token.

Refreshing happens automatically; if you start two CLI commands at the same
time, the second one may offer a refresh token that was just replaced. Within
ten seconds that only gives `INVALID_GRANT` and the session stays; if an old
refresh token turns up again later, Toon revokes the whole session,
because then somebody else has it. If a platform administrator deactivates
you, all your linked sessions disappear; after reactivation you link again.

## 7. CLI and server compatibility

The CLI and the server are released independently. They are coupled through
the HTTP API, whose contract version the server sends as the `API-Version`
response header (for example `1.0.0`).

- Within a major version the server keeps the API backward compatible, so an
  older CLI keeps working against a newer server.
- A breaking change bumps the major, and ships together with a new CLI. A
  pull request check refuses one without it; minor and patch follow from
  what a release changed in the schema (`docs/releasing.md`).
- The CLI reads `API-Version` on every response, before it looks at the body.
  If the server's major is higher than the one the CLI supports, it stops with
  exit code 1 and `Error: this server speaks API 2.x, this Toon CLI (<version>)
  supports API 1.x. Install a newer CLI: ...`. A missing or malformed header
  is ignored.
- `toon --version` prints the installed version (`toon-cli 2026.10.1`). The CLI
  also identifies itself on every request as `User-Agent: toon-cli/<version>`.

### A new major

There is only API 1 so far. When a second major comes, the
[NL API Design Rules 2.2.2](https://gitdocumentatie.logius.nl/publicatie/api/adr/2.2.2/)
set what happens to the first (`/core/transition-period`,
`/core/deprecation-schedule`):

- **The old major stays.** `/-/api/v1` keeps running next to `/-/api/v2`
  for a limited and fixed transition period, and no more than two majors
  run at once.
- **The schedule is public before the transition starts:** when v1 was
  deprecated and the date it goes away, under `### Deprecated` in
  `CHANGELOG.md` and in these docs. Members who use the API through a
  linked repository or the CLI hear about it directly as well.
- **Every v1 response says so** during the transition: `Deprecation`
  ([RFC 9745](https://www.rfc-editor.org/rfc/rfc9745), the date v1 was
  deprecated, as `@<unix time>`) and `Sunset`
  ([RFC 8594](https://www.rfc-editor.org/rfc/rfc8594), the date it goes
  away, as an HTTP date).
- **The CLI that speaks v2 comes out before v1 goes away**, so an upgrade
  is possible during the whole transition.

How long the transition lasts is decided when v2 is planned.

## 8. Toon is not an archive

Published government content can be an archival record under the
Archiefwet. Toon is a publishing platform, not a records system, and it
does not keep what it serves:

- Every night Toon removes the live versions older than the ones a site
  keeps: the 5 previous live versions by default (§4). A site admin sets
  another number per site, and `0` keeps them all.
- Previews expire automatically after thirty days without a new deploy.
- A site admin can delete a site and a group admin a whole group, with
  every version in it.
- Feedback on a site goes by itself: the screenshot of a resolved item after
  30 days, a resolved item after 90 and an item that stays open after 365,
  by default (§10).
- The content volume is not backed up as an archive, and nothing in Toon
  records that a page was an official publication.

The publishing organisation keeps its own records. What has to be
preserved goes to the organisation's own archive, in line with its
selection list (selectielijst), before it is published here or when it
is withdrawn. Do not treat the `_version` view or the retained versions
as that archive.

## 9. Moving over from Plak

Toon was called Plak. The old hosts `beheer.plak.rijks.app` and
`plak.rijks.app` redirect to `beheer.toon.rijks.app` and `toon.rijks.app`,
so links keep working. A visitor who came in through a secret link opens the
full link once more, because the cookie it set belongs to the old host.
Publishing does not follow a redirect:
a CLI from before the rename stops with `Error: Plak is now called Toon.
Nothing was published. Point this client at https://beheer.toon.rijks.app.`
Everyone signs
in to the admin again once, and a CLI session from before the rename no longer
works, so each machine runs `toon login` once. `<tag>` below is the first release tag under
the name Toon, or a later one.

### A workflow

GitHub follows the rename for a `uses:` line as well, so a workflow that
still names `DigiGilde/plak` keeps running the action from before the
rename. That action publishes to the old host, stops with the error above
and publishes nothing. Change two lines in every step that uses the action,
the repository in `uses:` and the `host`:

```diff
-      - uses: DigiGilde/plak/actions/publish@<old-commit-sha>
+      - uses: DigiGilde/toon/actions/publish@<new-commit-sha>  # <tag>
         with:
-          host: https://beheer.plak.rijks.app
+          host: https://beheer.toon.rijks.app
```

Pin the new line to the commit of `<tag>` (§3). The action and the CLI still
translate the old DigiGilde hosts to the new ones and warn on stderr, so a
workflow that only changed its `uses:` line keeps publishing for now. Change
`host` anyway. A GitHub deployment that the old action made is still found
and switched off, so no old deployment stays active.

`PLAK_BASE_PATH` in your own build needs no change. Toon never reads it, and
the examples in §2 and §3 call it `TOON_BASE_PATH`. A build that writes
absolute URLs with the content origin (§2) has to be built again with
`https://toon.rijks.app` and published, because files that a page loads from
`https://plak.rijks.app` are blocked (§5).

### The CLI

The old `plak` command stops working at the move. Remove it, install the new
one and sign in again:

```bash
uv tool uninstall plak
uv tool install "git+https://github.com/DigiGilde/toon@<tag>#subdirectory=cli"
toon login
```

The new CLI starts clean. Its configuration directory is `toon`
(`~/.config/toon`) and its keyring entries are `toon:<host>`, and it does
not read the `plak` ones, which can be deleted. `TOON_HOST`, `TOON_SITE_ID`,
`TOON_ACCESS_TOKEN` and `TOON_CONFIG_DIR` replace the `PLAK_` names, which
the CLI no longer reads.

### The plugin

The marketplace and the plugin are both called `toon` now, so `plak@plak` is
no longer found. Remove the old marketplace, add the new one and install the
plugin. The skill is `/toon:toon-publish` from then on.

```text
/plugin marketplace remove plak
/plugin marketplace add DigiGilde/toon
/plugin install toon@toon
```

## 10. Feedback on your site

A site admin can let visitors give feedback on the site's pages. A visitor
points at a spot or an area, selects a text or comments on the page as a whole, with a
screenshot if they want, and your team reads it, answers it and marks it
resolved on the site's "Feedback" tab or with `toon feedback`. It is off until
a site admin turns it on. The rules behind it are in `docs/design.md` §16.

### Turning it on

A line at the top of the site's "Feedback" tab says where the site stands. The
button "Feedbackinstellingen" (feedback settings) opens a panel with the
settings, for site admins. Everyone else finds only their own email about new
feedback there. Under "Feedback verzamelen" (collecting feedback), a site admin turns on
"Feedback toestaan" (allow feedback), and each change saves at once. Two
choices follow:

- "Wie mag feedback geven" (who may give feedback): "Alleen met een account"
  (only with an account, the default), "Ook met een zelf ingevulde naam" (also
  with a name they type themselves) or "Ook zonder naam" (also without a
  name). With an account, a visitor signs in and says yes once, with a tick
  and a press on a page of Toon that names what your team will see with their
  feedback: their name and their verified email address, each when there is
  one, the address for your site's editors and admins only. A visitor who is
  signed in but did not say yes can still give feedback with a name or
  without one, as far as your choice allows, also on a site that needs a
  sign-in. That works for a visitor who came in through a secret link as
  well: they sign in, say yes and send with their account while the link
  lets them see the page.
- "Ook op de live site" (on the live site too), off by default: without it
  only the previews of your site get the button.

The CLI does not offer these switches: they are a decision for the site's
admin in the admin environment.

When your site is public, or one of its previews is public by an access of
its own, and it takes feedback without an account, the tab warns that you
are collecting from the public, also while only the previews take feedback:
a preview follows the site's access. Expect spam: the site takes nothing new
once the installation's limit of open items is reached (500 by default), and
your organisation names the collection in its own privacy statement too.

When feedback is on but no page carries the button, the tab says so with the
settings, and in the list while that is empty. That is a site without
previews whose live site does not take feedback (turn on "Ook op de live
site", or publish a preview with the CLI or from your repository), or a site
that takes feedback on its live site but has no version there yet and no
previews (publish one first).

### What Toon adds to your pages

Where the button is on (your previews, and with "Ook op de live site" your
live site), Toon adds one script tag to each HTML page as it serves it, right
after the doctype:

```html
<script src="/-/feedback/widget.<hash>.js" defer data-toon-feedback="..."></script>
```

Your files do not change: the version stays as you published it. A
`_version` view, your `404.html` and every request that is not a navigation
(a `fetch`, a script, an iframe) get the file as published. The script puts a
"Feedback" button at the bottom right of the window, which moves out of the
way of an element of your page that has keyboard focus, inside a shadow root
of its own and outside the flow of your layout, with its styles in px, so
your CSS does not reach it and your layout does not shift for it. It uses
no browser storage, no cookies, no global variable and no custom element. Key
and input events that start inside it stop there, so your page's shortcuts
do not see what a visitor types in it. It is hidden in print.

What to keep in mind:

- The widget adds one element to the end of `body`,
  `<div data-toon-feedback-host>`. A script that walks the children of
  `body` meets it.
- A page larger than 10 MiB once decoded, a page that starts with a UTF-16
  byte order mark, and a page with no place for the tag in its first 64 KiB
  get no button.
- The tag's configuration holds a token for this page view and no name or
  email address, and your page's own scripts can read it. After a visitor
  said yes to feedback with their account, the scripts on your page can also
  send feedback in that visitor's name on your site, until they log out or
  their session ends. With the shielding from other sites off, the pages of
  every other site whose shielding is off can do that too, and read, reply
  to and delete that visitor's own feedback on your site, for twelve hours
  after the page view. On a site that takes feedback with accounts, run only
  scripts you trust, and keep the shielding on.
- The query parameter `key` and the fragment `#toon-feedback=` belong to
  Toon. The site team's links to an item open your page with that fragment,
  and on a page that carries the feedback button the widget takes it off the
  address and marks the place.

### No caching for your HTML

Where the button is on, the HTML page a visitor opens is never stored and
never confirmed with a `304 Not Modified`: the answer to a navigation is
`Cache-Control: no-store`, also when the button stays out, because the page
carries a token for this visitor and this view. A page with the button goes
out uncompressed. So every view of a page transfers it in full, which costs
more for a large page than before. Every answer for such a page carries
`Vary: Sec-Fetch-Dest`. Your other files (CSS, scripts, images) keep the
caching they had.

### Under the shielding

The button works on a shielded site ("Afschermen van andere sites" on, §2).
It is a classic script, which loads under the shielding, and its calls to
Toon go out without a cookie and with `Origin: null`, which the feedback API
accepts. Two things are different there:

- In a screenshot your site's own images appear as grey areas: the page's
  opaque origin cannot read them back. The widget says so before the visitor
  sends.
- While a screenshot is made, the browser stops the screenshot's request for
  each such image before it goes out, and the console says so for each one.
  Chrome and Edge show
  `Fetch API cannot load ... Request mode is "same-origin"` and a
  `Failed to fetch` warning from the screenshot library. Firefox shows only
  that warning, as `NetworkError when attempting to fetch resource.`, and
  Safari as `Load failed`. That is expected.

### Which browsers get the button

Toon adds the button only to a request that the browser marks as a
navigation, with the header `Sec-Fetch-Dest: document`, because a page's own
script cannot send that header. Chrome and Edge send it from version 80,
Firefox from 90 and Safari from 16.4 (MDN browser compatibility data). An
older browser gets your page without the button.

### Your accessibility statement

With the button on your live site, it is part of every HTML page there, and
your accessibility statement covers it like the rest of the page. It is
built for WCAG 2.2 AA: a landmark labelled "Feedback" with a button that
carries visible text, the whole flow by keyboard (the arrow keys move a
crosshair to point at a spot and Enter picks it, which the bar of the overlay
says once the keyboard is in use, and Escape steps back), an area by dragging
or without it ("Gebied zonder slepen" in the bar: two clicks on its corners,
or the arrow keys and Enter, WCAG 2.5.7), announcements
through a status region, a panel that becomes a sheet at the bottom of the
screen below 600 pixels, with Tab kept inside it, and support for forced
colours, a dark colour scheme and reduced motion. It has not been audited,
nor tried with a screen reader, in Safari or Firefox, or on a touch device.
Toon's own checks run axe-core on the open widget in Chromium
(`e2e/tests/feedback.spec.ts`).

### How visitors hide it

The button's menu has "Knop verbergen" (hide the button). "Een minuut" (one
minute) hides it on that page for a minute. "Tot je de browser sluit" (until
you close the browser) hides it on the whole site, live and previews, until
the browser closes and for twelve hours at most, and first shows the link
that brings it back. That choice sets a cookie that holds the site and when
the hiding ends, sealed by Toon, and nothing about the visitor.

### Reading and answering it

In an item on the "Feedback" tab, "Bekijken op de site" (show on the site)
opens the page it is about and, where that page carries the feedback button,
marks the place. With feedback off, or for an item from the live site while
"Ook op de live site" (on the live site too) is off, a line beside the
button says that the page opens without marking it. For an item from a
preview that is gone or has expired, the item says instead that the place
can no longer be viewed. A reply, written there or
with `toon feedback`, reaches a submitter who sent with their account, under
"Mijn feedback" (my feedback) in the button, with your name.

### Open feedback in a GitHub issue

A workflow in the repository of your site can keep one issue up to date with
how much feedback is open, on the live site and per preview, and say the same
in a comment on each pull request. Your team then sees in GitHub that
something waits in Toon. The issue is called
`Feedback on Toon: group/site` and holds numbers and links, never a comment, a
page or who gave the feedback. It opens with the first open feedback, closes
once everything is resolved and opens again when new feedback comes in. Closing
it by hand resolves nothing: the next run opens it again.

```yaml
# .github/workflows/toon-feedback.yml
name: Toon feedback

on:
  schedule:
    - cron: "17 * * * *"
  workflow_dispatch:

permissions: {}

concurrency:
  group: toon-feedback

jobs:
  issue:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    permissions:
      id-token: write
      issues: write
      pull-requests: write
    steps:
      - uses: DigiGilde/toon/actions/feedback@<commit-sha>
        with:
          host: https://beheer.toon.example.org
          site: team-aurora/website
          site-id: <site-id>
          comment-on-pr: "true"
```

It needs no secret: Toon checks the ID token of the job against the
repository linked to the site, as with a deploy (§3). One workflow serves the
whole repository, however many pull requests are open. With several sites in
one repository, add a step per site: each gets an issue of its own.

With `comment-on-pr: "true"`, an open pull request gets a comment once there
is open feedback on its preview `pr-<number>`:

```markdown
### Feedback on Toon preview `pr-42` of team-aurora/website

3 open feedback items wait in [Toon](https://beheer.toon.example.org/team-aurora/website/feedback?target=preview&ref=pr-42#toon-feedback-<hash>-open): 2 new, 1 seen.

A workflow in this repository updates these numbers on a schedule.
```

Each site has one comment on a pull request, edited when the numbers change.
It reads "No open feedback in Toon." once everything is resolved. The end of
the link is how the workflow finds the comment again. While feedback is
open the pull request has the label `toon-feedback`, so the list of pull
requests shows it too. A closed or locked pull request gets no new comment. The
comment is separate from the one with the link to the preview (§3), which the
publish action writes anew on every push. If you want only the feedback issue
and no comments, leave out `comment-on-pr` and `pull-requests: write`. Comments
and labels that are already there then stay as they are. Remove them by hand, as
you would after you take one of several sites out of the workflow.

- **How often** is the `cron` line, so every repository chooses for itself.
  GitHub runs a schedule every five minutes at most, can start it late when it
  is busy, most of all at the start of the hour, and runs it from the default
  branch only.
- **What it costs.** In a private repository every run counts for the Actions
  minutes, rounded up to a whole minute: hourly is some 720 minutes a month.
- **When it stops.** GitHub turns a schedule off in a public repository after
  60 days without activity there. The runs are on the Actions tab. An open
  issue also says on which day it was last checked. A closed one is not
  touched while nothing is open.
- **Who gets a message.** GitHub notifies the people who watch the repository
  when the issue opens, and the people in a pull request when it gets its
  comment. A changed number is an edit, so new feedback on top of what is
  already open sends no message, and neither does new feedback on a pull
  request that already has a comment.
- **Previews.** A preview named `pr-<number>`, as in the workflow of §3, has a
  row of its own that links to the pull request. Previews with any other name
  are counted together, because their names may say more than the readers of
  the repository should know. Feedback on a preview that is gone still counts
  until it is resolved.
- **A site that should not be named.** The issue and the comments name the site
  by default, also a site that only some people may open. `show-site: "false"`
  leaves the name and the links out of both, and the action then needs `site-id`.
  Pass `site` as a secret as well (`site: ${{ secrets.TOON_SITE }}`), because
  the run log shows the inputs. Do this from the first run: GitHub keeps the
  earlier texts of an issue and a comment. It covers the feedback action
  only: a workflow in the same repository that publishes the site can name it
  in its log, summary, deployments and comments.
- **The label** `toon-feedback` is how the workflow finds the feedback
  issue and the comments to update, so leave it on.
- **Keep the job to this one step.** `id-token: write` holds for the whole job,
  and an ID token of this repository can also publish to the site.
- **No code from a pull request runs here**, also not from a fork: the schedule
  runs from the default branch, and the job checks nothing out.
- **Requests to GitHub.** Every pull request with the label costs a request or
  two per run, out of the 1,000 an hour that all workflows of a repository
  share. With hundreds of them, keep the schedule hourly.
- **Before you rename a site**, let the workflow run once with `site-id`. Without
  it, the issue and the comments under the old address are not updated any more.

The action works on GitHub Actions only. The endpoint behind it,
`GET /-/api/v1/sites/{group}/{site}/feedback-counts`, takes an ID token from
Forgejo Actions too (`docs/design.md` §16.11).

This action takes a `github-token` as well, and the advice in §3 to keep to the
workflow's own token holds here too: with another token, new feedback from a
visitor can start the workflows that run on what the action writes.

### New feedback in Mattermost

A site admin can have new feedback announced in a Mattermost channel,
where the organisation running Toon allows that Mattermost server. Paste an
incoming webhook on the "Feedback" tab, under "Feedbackinstellingen"
(feedback settings), or let the CLI make it:

```bash
toon site mattermost team-aurora/website                       # what is set now
toon site mattermost team-aurora/website \
  https://mattermost.example.org/aurora/channels/site-feedback # set this channel
```

The link is the one "Copy link" on the channel gives. The CLI asks for a
Mattermost access token of your own, without showing it, makes the webhook
with it and gives Toon the address. The token goes to Mattermost only and is
not stored. In a script, set it in `MATTERMOST_TOKEN`: there is no flag for
it, because an argument ends up in the shell history. You need:

- the role `admin` on the site;
- in Mattermost, membership of the channel and the right to manage incoming
  webhooks in the team, which by default only team and system admins have;
- a Mattermost server that has incoming webhooks and personal access tokens
  turned on.

`--language nl` or `--language en` sets the language of the posts, by default
the one you chose in Toon. A site that already has a channel keeps it unless
you pass `--replace`; the old webhook then stays in Mattermost until you
remove it there. Exit codes as for every command: `0` set, `1` refused or
unreachable, `2` wrong usage or no token.

A post holds the page, the kind of feedback and a link to Toon, not the text
or who sent it. "Testbericht sturen" (send test message) under
"Feedbackinstellingen" shows whether it arrives.
