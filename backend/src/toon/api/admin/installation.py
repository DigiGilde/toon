"""The settings of this installation a client builds on: `GET /-/api/v1/config`.

Behind the session, unlike `GET /-/api/v1/operator`: only signed-in pages of the
SPA read it, and it says how publishing from CI is set up.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import Field

from toon.api.admin.contract import _errors
from toon.api.admin.dependencies import ActiveMember
from toon.api.admin.serialization import _content_base
from toon.api.docs import TAG_INSTALLATION
from toon.api.schema import ApiModel
from toon.constants import SLUG_REDIRECT_DAYS


class InstallationConfig(ApiModel):
    """The settings of this installation: the same for every member."""

    content_base_url: str = Field(
        description=(
            "Origin on which the published content lives. The SPA builds public URLs, preview links "
            "and secret links on it. Always a different host than the admin interface: content and admin "
            "never share an origin."
        ),
        examples=["https://sites.toon.example"],
    )
    ci_forgejo_hosts: list[str] = Field(
        description=(
            "The Forgejo instances whose CI ID tokens Toon accepts (`TOON_CI_FORGEJO_HOSTS`), as "
            "base URL. GitHub is always accepted and is not listed here."
        ),
        examples=[["https://code.overheid.nl"]],
    )
    ci_audience: str = Field(
        description=(
            "The audience a CI workflow must request for its ID token: exactly `TOON_BASE_URL`. That "
            "is also the value for the `host` input of the Toon action."
        ),
        examples=["https://beheer.toon.example"],
    )
    slug_redirect_days: int = Field(
        description=(
            "Through how many days after a change of address the old addresses of a group or site still redirect, "
            "until midnight, Amsterdam time. The SPA takes the number from here, so its texts say what the server "
            "does."
        ),
        examples=[SLUG_REDIRECT_DAYS],
    )


def _ci_audience(request: Request) -> str:
    """What a CI workflow asks its ID token for; TOON_BASE_URL exactly, or the
    request origin in dev, where CI tokens are refused anyway."""
    base_url = request.app.state.settings.base_url
    return base_url or str(request.base_url).rstrip("/")


def installation_config(request: Request) -> InstallationConfig:
    return InstallationConfig(
        content_base_url=_content_base(request),
        ci_forgejo_hosts=list(request.app.state.settings.forgejo_hosts),
        ci_audience=_ci_audience(request),
        slug_redirect_days=SLUG_REDIRECT_DAYS,
    )


def add_routes(router: APIRouter) -> None:
    @router.get(
        "/config",
        tags=[TAG_INSTALLATION],
        summary="The settings of this installation",
        response_description="The settings, the same for every member.",
        description=(
            "Returns the settings of this installation that a client needs to build links and CI workflows: the "
            "origin of the published content, what CI publishing accepts, and how long an old address redirects. "
            "They only change when the installation is configured or updated, so a client can ask once and keep the "
            "answer.\n\n"
            "**Who can call this:** any active member with a valid admin session."
        ),
        responses=_errors(),
    )
    async def config(request: Request, _member: ActiveMember) -> InstallationConfig:
        return installation_config(request)
