"""How much feedback on a site is open, for a workflow of its linked repository.

Numbers alone: the answer goes into an issue of a repository that may be
public, about a site that may not be, so nothing a visitor or a member typed
is in it.
"""

from __future__ import annotations

import re

from fastapi import APIRouter, Request
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.responses import Response

from toon.api.deploys.auditing import AUDIT_ACTION_FEEDBACK_COUNTS, _audit
from toon.api.deploys.auth import _auth_refs, _authenticate_ci, _target_site, ci_error
from toon.api.docs import SECURITY_BEARER, TAG_FEEDBACK
from toon.api.errors import ApiError, error_responses
from toon.api.schema import ApiModel
from toon.audit import vocabulary
from toon.audit.log import ANONYMOUS
from toon.ci import trust
from toon.ci.tokens import CiTokenError
from toon.constants import FeedbackStatus
from toon.models.feedback import FeedbackItem
from toon.models.publication import VersionTarget

# The one form of ref that is named: a pull request number says nothing the
# repository does not know. Any other ref can be a name a member chose for a
# preview made outside the repository.
_PULL_REQUEST_REF_RE = re.compile(r"pr-[1-9][0-9]{0,9}")

router = APIRouter()


class OpenFeedback(ApiModel):
    """How many open feedback items there are, per status."""

    new: int = Field(default=0, description="Items nobody of the site team has marked seen yet.", examples=[2])
    seen: int = Field(default=0, description="Items marked seen and not yet resolved.", examples=[1])


class PreviewOpenFeedback(OpenFeedback):
    """The open feedback given on one preview."""

    ref: str = Field(description="Ref of the preview: `pr-` and a number.", examples=["pr-42"])


class FeedbackOpenCounts(ApiModel):
    """The open feedback of a site in numbers, without anything a visitor wrote."""

    live: OpenFeedback = Field(description="The open items given on the live site.")
    previews: list[PreviewOpenFeedback] = Field(
        description=(
            "The open items per preview whose ref is `pr-` and a number, highest number first, also once that "
            "preview is gone. A preview without open items is not in the list."
        )
    )
    other_previews: OpenFeedback = Field(
        description=(
            "The open items given on every other preview together. Their refs are left out: a member may have "
            "chosen one that the readers of the repository should not see."
        )
    )


def _counts(rows: list[tuple[VersionTarget, str | None, FeedbackStatus, int]]) -> FeedbackOpenCounts:
    live = OpenFeedback()
    other_previews = OpenFeedback()
    previews: dict[str, PreviewOpenFeedback] = {}
    for target, ref, status, number in rows:
        if target == VersionTarget.LIVE:
            counted = live
        elif ref is not None and _PULL_REQUEST_REF_RE.fullmatch(ref):
            counted = previews.setdefault(ref, PreviewOpenFeedback(ref=ref))
        else:
            counted = other_previews
        if status == FeedbackStatus.NEW:
            counted.new += number
        else:
            counted.seen += number
    return FeedbackOpenCounts(
        live=live,
        previews=sorted(previews.values(), key=lambda one: int(one.ref.removeprefix("pr-")), reverse=True),
        other_previews=other_previews,
    )


@router.get(
    "/sites/{group_slug}/{site_slug}/feedback-counts",
    tags=[TAG_FEEDBACK],
    openapi_extra={"security": [{SECURITY_BEARER: []}]},
    summary="Open feedback in numbers, for CI",
    response_description="How many items are open on the live site and per preview.",
    description=(
        "How much feedback on this site still waits for the site team: the items with status `new` and `seen`, "
        "on the live site and per preview. Numbers alone, so a workflow can put them in an issue of a public "
        "repository: no text, page, submitter or time is in the answer. Reading the feedback itself takes a "
        "role on the site.\n\n"
        "**Who can call this:** only a CI ID token from GitHub or Forgejo Actions "
        "(`Authorization: Bearer <JWT>`) from the repository linked to this site, from any event and any branch, "
        "with the same audience as for a deploy. A CLI token and an admin session are refused: a member reads the "
        "counts with the feedback itself, at `GET /sites/{groupSlug}/{siteSlug}/feedback`."
    ),
    responses=error_responses(
        {
            401: (
                "No bearer token was sent (`NO_AUTHENTICATION`), it is not a CI ID token (`TOKEN_INVALID`), or "
                "the CI token is refused: it does not come from GitHub or a configured Forgejo "
                "(`CI_ISSUER_UNKNOWN`), the signature is invalid or the token is expired, not yet valid or used "
                "before (`CI_TOKEN_INVALID`), or its audience is wrong or names a site that the token's "
                "repository is not linked to, whatever the address (`CI_AUDIENCE_MISMATCH`). The response then "
                "carries `WWW-Authenticate: Bearer`."
            ),
            403: (
                "The repository is not linked to this site (`CI_REPOSITORY_NOT_TRUSTED`), or the token names no "
                "site id while the link of this site requires one (`CI_SITE_ID_REQUIRED`)."
            ),
            404: "Unknown group or unknown site (`UNKNOWN_SITE`).",
            409: (
                "The token is bound to a site that is not at this address, and the token's repository is linked "
                "to that site (`SITE_MOVED`). The `detail` names the current address of that site."
            ),
            429: "The rate limit budget is used up; try again later.",
            503: (
                "The CI provider cannot be reached to fetch the keys or to check the repository "
                "(`CI_PROVIDER_UNREACHABLE`); try again later."
            ),
        }
    ),
)
async def feedback_counts(
    request: Request, response: Response, group_slug: str, site_slug: str
) -> FeedbackOpenCounts:
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    refs: dict = {"group": group_slug, "site": site_slug}
    actor = ANONYMOUS
    try:
        auth, token = await _authenticate_ci(request)
        actor = auth.actor
        refs.update(_auth_refs(auth))
        async with factory() as db:
            _, site = await _target_site(request, db, auth, group_slug, site_slug, refs)
            try:
                await trust.trusted_repository(db, token, site, request.app.state.ci_providers)
            except CiTokenError as error:
                raise ci_error(error) from None
            rows = (
                await db.execute(
                    select(FeedbackItem.target, FeedbackItem.preview_ref, FeedbackItem.status, func.count())
                    .where(
                        FeedbackItem.site_id == site.id,
                        FeedbackItem.status.in_((FeedbackStatus.NEW, FeedbackStatus.SEEN)),
                    )
                    .group_by(FeedbackItem.target, FeedbackItem.preview_ref, FeedbackItem.status)
                )
            ).all()
    except ApiError as error:
        # Reading writes no row, as with the feedback itself. A refused token
        # does: the generic handler would name neither its repository nor a
        # replay.
        await _audit(request, actor, AUDIT_ACTION_FEEDBACK_COUNTS, vocabulary.REFUSED, error.reason, refs)
        raise
    response.headers["Cache-Control"] = "no-store"
    return _counts([tuple(row) for row in rows])
