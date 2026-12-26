"""The counts of open feedback for a workflow (api/deploys/feedback_counts.py).

Which token opens which site is the decision table in `test_ci_binding.py`.
Here: what the numbers count, that nothing but numbers leaves, and that no
other way in than a CI ID token exists.
"""

# The fixture `binding` is imported, and a test argument of that name reads as
# a redefinition to ruff.
# ruff: noqa: F811

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from helpers_ci import AUDIENCE, FORGEJO_HOST
from helpers_oidc import set_session_cookie
from sqlalchemy import select
from test_ci_binding import (  # noqa: F401 - fixtures are found by name
    GROUP,
    REPOSITORY,
    Binding,
    binding,
)
from test_deploy_api import _bearer, _cli_login
from test_feedback_admin_api import _account_item, _item

from toon.api.deploys import is_feedback_counts_endpoint
from toon.constants import FeedbackStatus
from toon.models.ci import CiProvider, SiteRepository
from toon.models.publication import VersionTarget

PATH = f"/-/api/v1/sites/{GROUP}/website/feedback-counts"
NOTHING = {"new": 0, "seen": 0}


def _resolved_at(status: FeedbackStatus) -> datetime | None:
    return datetime.now(UTC) if status == FeedbackStatus.RESOLVED else None


async def _preview_item(binding: Binding, ref: str, status: FeedbackStatus = FeedbackStatus.NEW) -> None:
    await _item(
        binding.factory,
        binding.y,
        target=VersionTarget.PREVIEW,
        preview_ref=ref,
        status=status,
        resolved_at=_resolved_at(status),
    )


async def _get(binding: Binding, token: str):
    async with binding.client() as client:
        return await client.get(PATH, headers=_bearer(token))


async def _refused(binding: Binding) -> list[tuple[str, str, str | None]]:
    return [(row.action, row.result, row.reason_code) for row in await binding.audit_rows()]


# -- What is counted ----------------------------------------------------------


async def test_the_counts_split_live_and_previews_and_leave_out_what_is_resolved(binding: Binding) -> None:
    await binding.link(binding.y, REPOSITORY, required=True)
    for status in (FeedbackStatus.NEW, FeedbackStatus.NEW, FeedbackStatus.SEEN, FeedbackStatus.RESOLVED):
        await _item(binding.factory, binding.y, status=status, resolved_at=_resolved_at(status))
    await _preview_item(binding, "pr-9")
    await _preview_item(binding, "pr-42")
    await _preview_item(binding, "pr-42", FeedbackStatus.SEEN)
    await _preview_item(binding, "pr-7", FeedbackStatus.RESOLVED)
    await _item(binding.factory, binding.x)

    response = await _get(binding, binding.token(True))

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    # No Preview row exists for either ref: feedback outlives its preview.
    assert response.json() == {
        "live": {"new": 2, "seen": 1},
        "previews": [{"ref": "pr-42", "new": 1, "seen": 1}, {"ref": "pr-9", "new": 1, "seen": 0}],
        "otherPreviews": NOTHING,
    }


async def test_a_ref_that_is_not_a_pull_request_number_is_counted_and_not_named(binding: Binding) -> None:
    await binding.link(binding.y, REPOSITORY, required=True)
    refs = ["reorganisatie-directie", "pr-0", "pr-007", "pr-12-geheim", "pr-12345678901"]
    for ref in refs:
        await _preview_item(binding, ref)
    await _preview_item(binding, refs[0], FeedbackStatus.SEEN)

    response = await _get(binding, binding.token(True))

    assert response.json() == {"live": NOTHING, "previews": [], "otherPreviews": {"new": len(refs), "seen": 1}}
    for ref in refs:
        assert ref not in response.text


async def test_nothing_a_visitor_wrote_or_is_leaves_with_the_counts(binding: Binding) -> None:
    await binding.link(binding.y, REPOSITORY, required=True)
    item = await _account_item(binding.factory, binding.y, comment="Het bedrag van 12 miljoen klopt niet")

    response = await _get(binding, binding.token(True))

    assert response.json()["live"] == {"new": 1, "seen": 0}
    for secret in ("miljoen", "Jansen", "jan.jansen", "gever-sub", "docs/", str(item.id)):
        assert secret not in response.text


# -- Who may read them --------------------------------------------------------


@pytest.mark.parametrize(
    "claims", [{"event_name": "schedule"}, {"event_name": "pull_request"}, {"ref": "refs/heads/x"}]
)
async def test_the_event_and_the_branch_do_not_matter(binding: Binding, claims: dict) -> None:
    """What may go live is a question for a deploy, not for a number."""
    await binding.link(binding.y, REPOSITORY, required=True)
    assert (await _get(binding, binding.token(True, **claims))).status_code == 200


async def test_a_request_without_a_token_is_401_also_with_an_admin_session(binding: Binding) -> None:
    async with binding.client() as client:
        bare = await client.get(PATH)
        set_session_cookie(client, binding.app, sub=binding.member.sso_subject, email=binding.member.email)
        signed_in = await client.get(PATH)

    for response in (bare, signed_in):
        assert response.status_code == 401
        assert response.json()["code"] == "NO_AUTHENTICATION"
        assert response.headers["www-authenticate"].startswith("Bearer")
    assert await _refused(binding) == [("feedback_counts", "refused", "NO_AUTHENTICATION")] * 2


async def test_a_cli_token_of_an_editor_is_refused(binding: Binding) -> None:
    token = await _cli_login(binding.factory, binding.member)
    response = await _get(binding, token)
    assert response.status_code == 401
    assert response.json()["code"] == "TOKEN_INVALID"
    assert await _refused(binding) == [("feedback_counts", "refused", "TOKEN_INVALID")]


async def test_a_token_is_good_for_one_reading_and_the_second_is_audited_as_a_replay(binding: Binding) -> None:
    await binding.link(binding.y, REPOSITORY, required=True)
    token = binding.token(True)
    first = await _get(binding, token)
    second = await _get(binding, token)
    assert first.status_code == 200
    assert second.status_code == 401
    assert second.json()["code"] == "CI_TOKEN_INVALID"
    assert await _refused(binding) == [("feedback_counts", "refused", "CI_TOKEN_REPLAYED")]


async def test_an_unreachable_forgejo_is_503_and_gives_no_numbers(binding: Binding) -> None:
    await binding.link(binding.y, REPOSITORY, required=True, provider=CiProvider.FORGEJO)
    binding.ci.failures[FORGEJO_HOST + "/api/v1/repos/minbzk/website"] = 502
    response = await _get(binding, binding.ci.token("forgejo", aud=f"{AUDIENCE}/-/sites/{binding.y.id}"))
    assert response.status_code == 503
    assert response.json()["code"] == "CI_PROVIDER_UNREACHABLE"


async def test_reading_the_counts_does_not_rewrite_the_link_after_a_rename(binding: Binding) -> None:
    """A deploy carries a renamed repository into the link; a GET changes nothing."""
    await binding.link(binding.y, {**REPOSITORY, "repo": "oude-naam"}, required=True)
    assert (await _get(binding, binding.token(True))).status_code == 200
    async with binding.factory() as db:
        assert (await db.scalar(select(SiteRepository.repo))) == "oude-naam"


# -- The one path the bearer header opens -------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "opens"),
    [
        ("GET", PATH, True),
        ("POST", PATH, False),
        ("GET", PATH + "/", False),
        ("GET", PATH + "\n", False),
        ("GET", f"/-/api/v1/sites/{GROUP}/a/b/feedback-counts", False),
        ("GET", f"/-/api/v1/groups/{GROUP}/feedback-counts", False),
    ],
)
def test_the_bearer_header_is_let_through_to_this_address_only(method: str, path: str, opens: bool) -> None:
    assert is_feedback_counts_endpoint(method, path) is opens


async def test_a_post_with_a_ci_token_stays_shut(binding: Binding) -> None:
    await binding.link(binding.y, REPOSITORY, required=True)
    async with binding.client() as client:
        response = await client.post(PATH, headers=_bearer(binding.token(True)))
    assert response.status_code == 401
