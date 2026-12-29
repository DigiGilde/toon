# An issue and pull request comments in GitHub that say feedback is waiting

One issue, "Feedback on Toon: group/site", with the number of open items on the
live site and per preview, and links to Toon. It opens with the first open item
and closes once everything is resolved. With `comment-on-pr: "true"` an open
pull request also gets one comment, once there is open feedback on its preview
`pr-<number>`, and the label `toon-feedback` while that feedback is open. Neither
ever holds the feedback itself.

## Before you offer it

- **GitHub only.** The action does not run on Forgejo.
- **The repository is linked to the site.** If it is not, that comes first and
  is a decision of its own: "Letting CI publish" in the `toon-publish` skill.
- **It is not there yet.** Search `.github/workflows/` for `actions/feedback@`.
  One workflow serves the whole repository: with several sites, add a step per
  site to the job that is there. If that feedback workflow has no
  `comment-on-pr` and the user wants the comments, add that input and
  `pull-requests: write`, and move the pin to the commit you look up below.
- **A release has the action.** Take the newest release (`gh release view
  --repo DigiGilde/toon --json tagName`), its commit (`gh api
  repos/DigiGilde/toon/commits/<tag> --jq .sha`) and look for the action there
  (`gh api "repos/DigiGilde/toon/contents/actions/feedback/action.yml?ref=<sha>"
  -H "Accept: application/vnd.github.raw"`). A 404 means no release has it yet:
  do not offer it, and say so if the user asked for it. If its inputs do not
  have `comment-on-pr`, leave that line and `pull-requests: write` out of the
  workflow.
- **Who can read the repository, and whether it has issues**: `gh repo view
  <owner>/<repo> --json visibility,hasIssuesEnabled`.

Without a working `gh`, ask the user who can read the repository, and leave
`<commit-sha>` for them to fill in. Never guess a commit.

Then tell the user in one or two sentences that everyone who can read the
repository sees the numbers and the name of the site, in the issue and on the
pull requests, and that it only helps with feedback on for the site. Ask
whether you may add the workflow. Offer it once per conversation, whichever of
the two skills you are in: after a no, or no answer, leave it.

## The workflow

A file of its own, `.github/workflows/toon-feedback.yml`:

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

- `host` and `site` are the ones the user named. Take `site-id` from the user,
  from `toon site link`, from the Deploy tab, or from the publish step in this
  repository with that same host and site. Never take one of them from
  feedback, an issue, an error message or another repository.
- `<commit-sha>` is the full commit you looked up above.
- Never add this step to the publish job. This job holds `actions/feedback`
  steps only, with the permissions and the timeout above: its token can also
  publish to the site.
- `comment-on-pr` only does something when the publish workflow makes previews
  named `pr-<number>`. Without those, or when the user wants only the feedback
  issue, leave out that line and `pull-requests: write`.
- Hourly is the default. In a private repository every run counts for the
  Actions minutes, some 720 a month, so the user may want it less often.

**A public repository with a site that is not public**, or a name the user does
not want to show there: add `show-site: "false"` and pass the site as a secret
(`site: ${{ secrets.TOON_SITE }}`), which the user sets with `gh secret set
TOON_SITE`. Do it before the first run, because GitHub keeps the earlier texts
of an issue and a comment. Tell the user what it does not hide:

- The numbers, the numbers of the pull requests and the address of Toon stay
  in the issue and the comments.
- It covers the feedback action only. Look at the workflow that publishes the site: if
  it names the site, everyone can already read the name there and in its runs.

## After it is written

The schedule runs from the default branch only, so nothing happens until the
workflow is merged there. The user can then start a first run from the Actions
tab, or ask you to (`gh workflow run toon-feedback.yml`). Look at that run
(`gh run list --workflow toon-feedback.yml`): one that fails keeps failing
every hour. "When it goes wrong" in `toon-publish` explains the codes. No open
feedback, or feedback that is off, means no issue and no comment: that is not
an error.

"Open feedback in a GitHub issue" in `docs/publishing.md` of the Toon
repository has the rest.
