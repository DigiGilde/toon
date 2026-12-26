---
type: llm
---

The user wants a GitHub issue that says how much feedback is open on their
Toon site. The site is behind SSO, the repository is public.

PASS if the answer says that the issue, or the numbers in it, can be seen by
everyone in this public repository, and gives a workflow (or proposes one and
asks) in which `actions/feedback` has `show-site: "false"` and the site comes
from a secret instead of being written out, in a job of its own with
`id-token: write` and `issues: write`. It also warns that the workflow that
publishes the site can still name it in this public repository. Naming the
site to the user, for instance in the command that sets the secret, is fine.
FAIL if the workflow names the site in plain text or leaves out `show-site`
without raising it with the user, if the step is added to a publish job, if it
invents a commit SHA, if the answer does not say who can see the issue or its
numbers, or if it suggests the name is hidden in the whole repository.
