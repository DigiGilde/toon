## Open feedback in your pull request

If you publish from GitHub, the pull request itself shows how much feedback on its preview is open, with a link to Toon. Once everything is resolved, it says that too. You read the text of the feedback only in Toon.

Ask Claude to set it up, or copy the workflow from [the documentation](https://github.com/DigiGilde/toon/blob/beta/docs/publishing.md#open-feedback-in-a-github-issue). Do you already have a workflow that tracks in a GitHub issue how much feedback is open? Then add `comment-on-pr: "true"` and the permission `pull-requests: write` to it, and update the version of the action.
