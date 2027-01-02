"""`GET /config`: the settings of the installation, and their deprecated copy
in `GET /me`.

Reuses the admin API fixtures.
"""

# Fixtures imported from test_admin_api are found by name, which ruff reads as
# a parameter shadowing the import.
# ruff: noqa: F811

from __future__ import annotations

from helpers_oidc import APP_BASE_URL, CONTENT_BASE_URL
from test_admin_api import (  # noqa: F401 - fixtures are found by name
    BASE,
    _new_member,
    app,
    client,
    content_root,
    data,
    factory,
    login,
)

from toon.api.openapi_file import schema
from toon.api.origin_guard import REASON_OTHER_ORIGIN
from toon.constants import SLUG_REDIRECT_DAYS
from toon.models.identity import MemberStatus

CONFIG = f"{BASE}/config"
SETTINGS = {"contentBaseUrl", "ciForgejoHosts", "ciAudience", "slugRedirectDays"}


def _configure(app, **settings: str | None) -> None:
    app.state.settings = app.state.settings.model_copy(update=settings)


class TestAnswer:
    async def test_it_holds_the_settings_and_nothing_else(self, client, app, data) -> None:
        login(client, app, sub="lid-a", email="a@example.nl")

        response = await client.get(CONFIG)

        assert response.status_code == 200
        assert response.json() == {
            "contentBaseUrl": CONTENT_BASE_URL,
            "ciForgejoHosts": ["https://code.overheid.nl"],
            "ciAudience": APP_BASE_URL,
            "slugRedirectDays": 30,
        }
        assert SLUG_REDIRECT_DAYS == 30

    async def test_the_content_origin_comes_without_a_trailing_slash(self, client, app, data) -> None:
        """The SPA puts a path behind it for every public, secret and preview link."""
        _configure(app, content_base_url="https://sites.toon.example/")
        login(client, app, sub="lid-a", email="a@example.nl")

        assert (await client.get(CONFIG)).json()["contentBaseUrl"] == "https://sites.toon.example"

    async def test_without_a_base_url_the_audience_is_the_origin_of_the_request(self, client, app, data) -> None:
        _configure(app, base_url=None)
        login(client, app, sub="lid-a", email="a@example.nl")

        assert (await client.get(CONFIG)).json()["ciAudience"] == APP_BASE_URL

    async def test_without_forgejo_hosts_the_list_is_empty(self, client, app, data) -> None:
        _configure(app, ci_forgejo_hosts="")
        login(client, app, sub="lid-a", email="a@example.nl")

        assert (await client.get(CONFIG)).json()["ciForgejoHosts"] == []


class TestRefusals:
    async def test_without_a_session_401(self, client, data) -> None:
        response = await client.get(CONFIG)

        assert response.status_code == 401
        assert response.json()["code"] == "NO_SESSION"

    async def test_a_deactivated_member_403(self, client, app, factory, data) -> None:
        await _new_member(factory, sub="oud-lid", email="oud@example.nl", status=MemberStatus.DEACTIVATED)
        login(client, app, sub="oud-lid", email="oud@example.nl")

        response = await client.get(CONFIG)

        assert response.status_code == 403
        assert response.json()["code"] == "MEMBER_DEACTIVATED"

    async def test_the_content_origin_403(self, client, app, data) -> None:
        login(client, app, sub="lid-a", email="a@example.nl")

        response = await client.get(CONFIG, headers={"Origin": CONTENT_BASE_URL})

        assert response.status_code == 403
        assert response.json()["code"] == REASON_OTHER_ORIGIN


class TestDeprecatedCopyInMe:
    async def test_me_still_gives_the_same_values(self, client, app, data) -> None:
        """A breaking change needs API 2 (docs/tdr/0008-api-has-its-own-semver.md)."""
        login(client, app, sub="lid-a", email="a@example.nl")

        me = (await client.get(f"{BASE}/me")).json()
        config = (await client.get(CONFIG)).json()

        assert {name: me[name] for name in SETTINGS} == config

    def test_the_schema_marks_exactly_those_fields_deprecated(self) -> None:
        fields = schema()["components"]["schemas"]["MyProfile"]["properties"]

        assert {name for name, field in fields.items() if field.get("deprecated")} == SETTINGS
