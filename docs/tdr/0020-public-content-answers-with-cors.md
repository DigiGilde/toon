# TDR-0020: Public content answers with a CORS header, the rest never does

- Status: Accepted
- Date: 2026-12-26

## Context

A shielded page has an opaque origin (TDR-0002). The browser fetches its
web fonts, module scripts and data as `Origin: null` without a cookie,
and refused them because content carried no CORS headers. So a site built
with Vite was blank under the default setting, and turning the shielding
off was the only way out. The question came up whether new sites should
start with the shielding off instead.

Rejected:

- Shielding off by default for new sites. A site can run JavaScript, and
  unshielded sites share an origin on which they can read each other's
  pages with the visitor's access.
- Shielding off by default for public sites only. Their scripts would
  still run on the origin they share with non-public unshielded sites.
- The header on non-public content as well, for `Origin: null` with
  credentials. `null` is the origin of every sandboxed page on the web,
  so it would open those sites to all of them.
- The header on shielded public sites only. A browser keeps the headers
  it cached with a file, up to a year, so turning the shielding on would
  break the files it already has.

## Decision

The shielding stays on by default. Public content is served with
`Access-Control-Allow-Origin: *`, never with credentials. Non-public
content, `_version` views, refusals and navigations to a page with the
feedback button carry no CORS header (`docs/security.md`, "Public
content is readable from any origin").

## Consequences

- A Vite build, a font of its own and a Pagefind search work on a
  shielded public site. Browser storage and workers from a URL do not.
- Such a site goes blank when its admin limits who may see it, because
  its files then need a cookie the browser does not send.
- Any web page can read public content through its visitor's browser. On
  an instance that only an internal network can reach, "public" is then
  wider than that network.
- The consequence in TDR-0002 about web fonts, ES modules and `fetch`
  holds for non-public sites only.

## Revisit when

Every site gets an origin of its own (TDR-0002), or an instance has to
keep public content inside an internal network.
