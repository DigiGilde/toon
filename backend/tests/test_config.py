import base64
import os
import traceback
from datetime import UTC, datetime
from pathlib import Path

import pytest

from toon.audit import chain, checkpoint, retention
from toon.config import ConfigurationError, WebhookServer, load_settings

ZAD_OIDC_VARIABLES = ("OIDC_DISCOVERY_URL", "OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET")
ZAD_SMTP_VARIABLES = ("SMTP_HOST", "SMTP_PORT", "SMTP_USERNAME", "SMTP_PASSWORD", "SMTP_FROM")


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch):
    for key in list(os.environ):
        if key.upper().startswith("TOON_") or key in ZAD_OIDC_VARIABLES or key in ZAD_SMTP_VARIABLES:
            monkeypatch.delenv(key, raising=False)


def _set_required_env(monkeypatch, **overrides):
    values = {
        "TOON_DB_URL": "postgresql+asyncpg://gebruiker:wachtwoord@localhost/toon",
        "TOON_CONTENT_ROOT": "/var/lib/toon/content",
        "TOON_OIDC_ISSUER": "https://idp.example.org",
        "TOON_OIDC_CLIENT_ID": "toon",
        "TOON_OIDC_CLIENT_PRIVATE_JWK": '{"kty": "RSA"}',
        "TOON_OIDC_REQUIRED_ACR": "urn:acr:hoog",
        "TOON_SESSION_SECRET": "x" * 32,
        "TOON_AUDIT_PEPPER": "y" * 32,
        "TOON_AUDIT_IP_KEY": base64.b64encode(b"z" * 32).decode(),
        "TOON_CONTENT_BASE_URL": "https://toon.example",
        "TOON_ENVIRONMENT": "dev",
    }
    values.update(overrides)
    for key, value in values.items():
        monkeypatch.setenv(key, value)


def test_missing_required_env_fails_with_clear_message(monkeypatch):
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_DB_URL" in str(excinfo.value)


def test_valid_configuration_loads_with_expected_defaults(monkeypatch):
    _set_required_env(monkeypatch)
    settings = load_settings()
    assert str(settings.db_url) == "postgresql+asyncpg://gebruiker:wachtwoord@localhost/toon"
    assert settings.environment == "dev"
    assert settings.base_url is None
    assert settings.spa_path == Path("../frontend/dist")
    assert settings.oidc_iss_required is False
    assert settings.ingest_max_body == 100 * 1024 * 1024
    assert settings.ingest_max_file == 50 * 1024 * 1024
    assert settings.ingest_max_total == 200 * 1024 * 1024
    assert settings.site_max_bytes == 500 * 1024 * 1024
    assert settings.live_versions_kept == 5
    assert settings.storage_min_free_bytes == 100 * 1024 * 1024
    assert settings.feedback_screenshot_max_bytes == 2 * 1024 * 1024
    assert settings.feedback_resolved_retention_days == 90
    assert settings.feedback_screenshot_retention_days == 30
    assert settings.feedback_open_retention_days == 365
    assert settings.ratelimit_feedback_max == 300
    assert settings.ratelimit_feedback_window_s == 60
    assert settings.ratelimit_feedback_global_max == 10000


def test_too_short_session_secret_refused(monkeypatch):
    _set_required_env(monkeypatch, TOON_SESSION_SECRET="te-kort")
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_SESSION_SECRET" in str(excinfo.value)


def test_too_short_audit_pepper_refused(monkeypatch):
    _set_required_env(monkeypatch, TOON_AUDIT_PEPPER="te-kort")
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_AUDIT_PEPPER" in str(excinfo.value)


def test_audit_lookup_daily_limit_defaults_to_25(monkeypatch):
    _set_required_env(monkeypatch)
    assert load_settings().audit_lookup_daily_limit == 25


def test_audit_lookup_daily_limit_from_env(monkeypatch):
    _set_required_env(monkeypatch, TOON_AUDIT_LOOKUP_DAILY_LIMIT="5")
    assert load_settings().audit_lookup_daily_limit == 5


def test_audit_lookup_daily_limit_below_one_refused(monkeypatch):
    _set_required_env(monkeypatch, TOON_AUDIT_LOOKUP_DAILY_LIMIT="0")
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "AUDIT_LOOKUP_DAILY_LIMIT" in str(excinfo.value)


def test_audit_lookup_daily_limit_above_upper_bound_refused(monkeypatch):
    _set_required_env(monkeypatch, TOON_AUDIT_LOOKUP_DAILY_LIMIT="1001")
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "AUDIT_LOOKUP_DAILY_LIMIT" in str(excinfo.value)


def test_live_versions_kept_from_env_and_zero_keeps_all(monkeypatch):
    _set_required_env(monkeypatch, TOON_LIVE_VERSIONS_KEPT="0")
    assert load_settings().live_versions_kept == 0


def test_negative_live_versions_kept_refused(monkeypatch):
    _set_required_env(monkeypatch, TOON_LIVE_VERSIONS_KEPT="-1")
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "LIVE_VERSIONS_KEPT" in str(excinfo.value)


# Every site feedback setting with a value of its own, unlike its default.
_FEEDBACK_SETTINGS_FROM_ENV = [
    ("feedback_screenshot_max_bytes", 1024 * 1024),
    ("feedback_resolved_retention_days", 30),
    ("feedback_screenshot_retention_days", 7),
    ("feedback_open_retention_days", 180),
    ("ratelimit_feedback_max", 100),
    ("ratelimit_feedback_window_s", 120),
    ("ratelimit_feedback_global_max", 5000),
]

_FEEDBACK_RETENTIONS = (
    "feedback_resolved_retention_days",
    "feedback_screenshot_retention_days",
    "feedback_open_retention_days",
)


@pytest.mark.parametrize(("attribute", "value"), _FEEDBACK_SETTINGS_FROM_ENV)
def test_a_feedback_setting_is_read_from_env(monkeypatch, attribute, value):
    _set_required_env(monkeypatch, **{f"TOON_{attribute.upper()}": str(value)})
    assert getattr(load_settings(), attribute) == value


@pytest.mark.parametrize("attribute", _FEEDBACK_RETENTIONS)
def test_a_feedback_retention_of_zero_keeps_and_is_accepted(monkeypatch, attribute):
    _set_required_env(monkeypatch, **{f"TOON_{attribute.upper()}": "0"})
    assert getattr(load_settings(), attribute) == 0


@pytest.mark.parametrize(
    ("attribute", "value"),
    [
        ("feedback_screenshot_max_bytes", 1),
        ("feedback_screenshot_max_bytes", 16 * 1024 * 1024),
        *((attribute, 3650) for attribute in _FEEDBACK_RETENTIONS),
        ("ratelimit_feedback_max", 1),
        ("ratelimit_feedback_window_s", 1),
        ("ratelimit_feedback_global_max", 1),
    ],
)
def test_a_feedback_setting_on_its_bound_is_accepted(monkeypatch, attribute, value):
    _set_required_env(monkeypatch, **{f"TOON_{attribute.upper()}": str(value)})
    assert getattr(load_settings(), attribute) == value


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("TOON_FEEDBACK_SCREENSHOT_MAX_BYTES", "0"),
        ("TOON_FEEDBACK_SCREENSHOT_MAX_BYTES", str(16 * 1024 * 1024 + 1)),
        ("TOON_FEEDBACK_RESOLVED_RETENTION_DAYS", "-1"),
        ("TOON_FEEDBACK_RESOLVED_RETENTION_DAYS", "3651"),
        ("TOON_FEEDBACK_SCREENSHOT_RETENTION_DAYS", "-1"),
        ("TOON_FEEDBACK_SCREENSHOT_RETENTION_DAYS", "3651"),
        ("TOON_FEEDBACK_OPEN_RETENTION_DAYS", "-1"),
        ("TOON_FEEDBACK_OPEN_RETENTION_DAYS", "3651"),
        ("TOON_RATELIMIT_FEEDBACK_MAX", "0"),
        ("TOON_RATELIMIT_FEEDBACK_WINDOW_S", "0"),
        ("TOON_RATELIMIT_FEEDBACK_GLOBAL_MAX", "0"),
    ],
)
def test_a_feedback_setting_out_of_its_bounds_is_refused(monkeypatch, variable, value):
    _set_required_env(monkeypatch, **{variable: value})
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert variable in str(excinfo.value)


def test_non_base64_audit_ip_key_refused(monkeypatch):
    _set_required_env(monkeypatch, TOON_AUDIT_IP_KEY="niet-base64!!!")
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_AUDIT_IP_KEY" in str(excinfo.value)


def test_wrong_length_audit_ip_key_refused(monkeypatch):
    _set_required_env(monkeypatch, TOON_AUDIT_IP_KEY=base64.b64encode(b"te-kort").decode())
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_AUDIT_IP_KEY" in str(excinfo.value)


def test_audit_ip_key_equal_to_audit_pepper_refused(monkeypatch):
    shared = base64.b64encode(b"z" * 32).decode()
    _set_required_env(monkeypatch, TOON_AUDIT_PEPPER=shared, TOON_AUDIT_IP_KEY=shared)
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_AUDIT_IP_KEY" in str(excinfo.value)


def test_audit_ip_key_equal_to_session_secret_refused(monkeypatch):
    shared = base64.b64encode(b"z" * 32).decode()
    _set_required_env(monkeypatch, TOON_SESSION_SECRET=shared, TOON_AUDIT_IP_KEY=shared)
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_AUDIT_IP_KEY" in str(excinfo.value)


def test_audit_pepper_equal_to_session_secret_refused(monkeypatch):
    """One leaked value would then both forge sessions and undo the
    pseudonymisation of every actor in the audit log."""
    shared = "g" * 32
    _set_required_env(monkeypatch, TOON_SESSION_SECRET=shared, TOON_AUDIT_PEPPER=shared)
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_AUDIT_PEPPER must differ from TOON_SESSION_SECRET" in str(excinfo.value)
    assert shared not in _full_traceback(excinfo.value)


def test_audit_ip_key_previous_absent_by_default(monkeypatch):
    _set_required_env(monkeypatch)
    settings = load_settings()
    assert settings.audit_ip_key_previous == ""
    assert settings.audit_ip_keys_previous_bytes == ()


def test_audit_ip_key_previous_decoded(monkeypatch):
    """One key, the only form before the list, still reads: as a list of one."""
    raw = b"p" * 32
    _set_required_env(monkeypatch, TOON_AUDIT_IP_KEY_PREVIOUS=base64.b64encode(raw).decode())
    settings = load_settings()
    assert settings.audit_ip_keys_previous_bytes == (raw,)


def test_non_base64_audit_ip_key_previous_refused(monkeypatch):
    _set_required_env(monkeypatch, TOON_AUDIT_IP_KEY_PREVIOUS="niet-base64!!!")
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_AUDIT_IP_KEY_PREVIOUS" in str(excinfo.value)


def test_audit_ip_key_previous_equal_to_audit_ip_key_refused(monkeypatch):
    shared = base64.b64encode(b"z" * 32).decode()
    _set_required_env(monkeypatch, TOON_AUDIT_IP_KEY=shared, TOON_AUDIT_IP_KEY_PREVIOUS=shared)
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_AUDIT_IP_KEY_PREVIOUS" in str(excinfo.value)


def test_audit_ip_key_previous_equal_to_audit_pepper_refused(monkeypatch):
    shared = base64.b64encode(b"q" * 32).decode()
    _set_required_env(monkeypatch, TOON_AUDIT_PEPPER=shared, TOON_AUDIT_IP_KEY_PREVIOUS=shared)
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_AUDIT_IP_KEY_PREVIOUS" in str(excinfo.value)


_BASE64_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"


def _ip_key(fill: str) -> str:
    return base64.b64encode(fill.encode() * 32).decode()


def _respelled(key: str) -> str:
    """The same 32-byte key with another last character: base64 ignores the
    two unused bits that character carries."""
    last = _BASE64_ALPHABET.index(key[-2])
    respelled = key[:-2] + _BASE64_ALPHABET[last ^ 1] + key[-1]
    assert respelled != key
    assert base64.b64decode(respelled, validate=True) == base64.b64decode(key)
    return respelled


def test_audit_ip_key_previous_is_a_list_newest_first(monkeypatch):
    """Kept in the configured order; whitespace around an entry and empty
    entries are what a hand-edited list picks up, not part of a key."""
    newer, older = b"n" * 32, b"o" * 32
    encoded_newer, encoded_older = base64.b64encode(newer).decode(), base64.b64encode(older).decode()
    _set_required_env(monkeypatch, TOON_AUDIT_IP_KEY_PREVIOUS=f" {encoded_newer} ,,\t{encoded_older}, ")
    settings = load_settings()
    assert settings.audit_ip_keys_previous_bytes == (newer, older)
    assert settings.audit_ip_key_previous == f"{encoded_newer},{encoded_older}"


@pytest.mark.parametrize("variable", ["TOON_AUDIT_PEPPER_PREVIOUS", "TOON_AUDIT_IP_KEY_PREVIOUS"])
@pytest.mark.parametrize("value", ["", " ", " , ,\t"])
def test_a_previous_list_of_only_separators_is_no_rotation(monkeypatch, variable, value):
    _set_required_env(monkeypatch, **{variable: value})
    settings = load_settings()
    assert settings.audit_peppers == ("y" * 32,)
    assert settings.audit_ip_keys_previous_bytes == ()


@pytest.mark.parametrize("bad", ["niet-base64!!!", base64.b64encode(b"te-kort").decode()])
def test_a_bad_later_entry_of_audit_ip_key_previous_refused(monkeypatch, bad):
    """Every entry is checked, not only the first."""
    _set_required_env(monkeypatch, TOON_AUDIT_IP_KEY_PREVIOUS=f"{_ip_key('p')},{bad}")
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "every entry of TOON_AUDIT_IP_KEY_PREVIOUS must be" in str(excinfo.value)
    assert "base64" in str(excinfo.value)


@pytest.mark.parametrize("respelled", [False, True], ids=["same-text", "other-spelling"])
def test_audit_ip_key_previous_listing_one_key_twice_refused(monkeypatch, respelled):
    key = _ip_key("p")
    again = _respelled(key) if respelled else key
    _set_required_env(monkeypatch, TOON_AUDIT_IP_KEY_PREVIOUS=f"{key},{_ip_key('o')},{again}")
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_AUDIT_IP_KEY_PREVIOUS lists the same key twice" in str(excinfo.value)
    assert key not in _full_traceback(excinfo.value)


@pytest.mark.parametrize("respelled", [False, True], ids=["same-text", "other-spelling"])
def test_audit_ip_key_previous_holding_the_current_key_further_on_refused(monkeypatch, respelled):
    current = _ip_key("z")
    listed = _respelled(current) if respelled else current
    _set_required_env(monkeypatch, TOON_AUDIT_IP_KEY=current, TOON_AUDIT_IP_KEY_PREVIOUS=f"{_ip_key('p')},{listed}")
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_AUDIT_IP_KEY_PREVIOUS must differ from TOON_AUDIT_IP_KEY" in str(excinfo.value)


def test_audit_ip_key_previous_equal_to_session_secret_refused(monkeypatch):
    shared = _ip_key("s")
    _set_required_env(
        monkeypatch, TOON_SESSION_SECRET=shared, TOON_AUDIT_IP_KEY_PREVIOUS=f"{_ip_key('p')},{shared}"
    )
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_AUDIT_IP_KEY_PREVIOUS must differ from TOON_SESSION_SECRET and TOON_AUDIT_PEPPER" in str(
        excinfo.value
    )
    assert shared not in _full_traceback(excinfo.value)


def test_two_audit_ip_keys_with_one_key_id_refused(monkeypatch):
    """A row names its key by the key id alone, so two keys behind one id would
    leave the rows of one of them unreadable. A real collision of 8 bytes of
    SHA-256 cannot be made for a test: a key id that is the same for every key
    stands in for it."""
    monkeypatch.setattr("toon.config._key_id", lambda key: b"\x00" * 8)
    _set_required_env(monkeypatch, TOON_AUDIT_IP_KEY_PREVIOUS=_ip_key("p"))
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    message = str(excinfo.value)
    assert "TOON_AUDIT_IP_KEY and TOON_AUDIT_IP_KEY_PREVIOUS hold two keys with the same key id" in message


def test_audit_pepper_previous_absent_by_default(monkeypatch):
    _set_required_env(monkeypatch)
    settings = load_settings()
    assert settings.audit_pepper_previous == ""
    assert settings.audit_peppers == ("y" * 32,)


def test_audit_peppers_are_the_current_one_then_the_previous_ones_in_order(monkeypatch):
    _set_required_env(monkeypatch, TOON_AUDIT_PEPPER_PREVIOUS=f" {'b' * 32} ,, \t{'a' * 32},")
    settings = load_settings()
    assert settings.audit_peppers == ("y" * 32, "b" * 32, "a" * 32)
    assert settings.audit_pepper_previous == f"{'b' * 32},{'a' * 32}"


def test_the_current_audit_pepper_is_still_taken_verbatim(monkeypatch):
    """Only the previous peppers are a list. The current one reads exactly as
    it always did, commas and outer whitespace included: reading it any other
    way would change every pseudonym it ever made."""
    pepper = "  een pepper, met een komma en spaties eromheen  "
    _set_required_env(monkeypatch, TOON_AUDIT_PEPPER=pepper)
    settings = load_settings()
    assert settings.audit_pepper == pepper
    assert settings.audit_peppers == (pepper,)


@pytest.mark.parametrize("value", ["a" * 32, "é" * 16])
def test_audit_pepper_previous_counts_bytes_not_characters(monkeypatch, value):
    _set_required_env(monkeypatch, TOON_AUDIT_PEPPER_PREVIOUS=value)
    assert load_settings().audit_peppers == ("y" * 32, value)


@pytest.mark.parametrize("value", ["te-kort-geheim", "a" * 31, "é" * 15, f"{'a' * 32},te-kort-geheim"])
def test_too_short_audit_pepper_previous_refused(monkeypatch, value):
    _set_required_env(monkeypatch, TOON_AUDIT_PEPPER_PREVIOUS=value)
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "every entry of TOON_AUDIT_PEPPER_PREVIOUS must be at least 32 bytes long" in str(excinfo.value)
    assert "te-kort-geheim" not in _full_traceback(excinfo.value)


@pytest.mark.parametrize("value", ["y" * 32, f"{'a' * 32},{'y' * 32}", f"  {'y' * 32}\t"])
def test_audit_pepper_previous_holding_the_current_pepper_refused(monkeypatch, value):
    """The likely slip in a rotation: the old pepper copied into the new
    variable without replacing the current one."""
    _set_required_env(monkeypatch, TOON_AUDIT_PEPPER_PREVIOUS=value)
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_AUDIT_PEPPER_PREVIOUS must differ from TOON_AUDIT_PEPPER" in str(excinfo.value)


def test_audit_pepper_previous_equal_to_session_secret_refused(monkeypatch):
    _set_required_env(monkeypatch, TOON_AUDIT_PEPPER_PREVIOUS=f"{'a' * 32},{'x' * 32}")
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_AUDIT_PEPPER_PREVIOUS must differ from TOON_SESSION_SECRET" in str(excinfo.value)


@pytest.mark.parametrize("ip_key_variable", ["TOON_AUDIT_IP_KEY", "TOON_AUDIT_IP_KEY_PREVIOUS"])
def test_audit_pepper_previous_equal_to_an_audit_ip_key_refused(monkeypatch, ip_key_variable):
    """One leaked value must not both undo the pseudonymisation and reveal full
    IP addresses, in whichever list of the two it was left behind."""
    shared = _ip_key("q")
    _set_required_env(monkeypatch, TOON_AUDIT_PEPPER_PREVIOUS=shared, **{ip_key_variable: shared})
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_AUDIT_PEPPER_PREVIOUS must differ from TOON_AUDIT_IP_KEY and TOON_AUDIT_IP_KEY_PREVIOUS" in str(
        excinfo.value
    )
    assert shared not in _full_traceback(excinfo.value)


def test_audit_pepper_previous_listing_one_pepper_twice_refused(monkeypatch):
    _set_required_env(monkeypatch, TOON_AUDIT_PEPPER_PREVIOUS=f"{'a' * 32},{'b' * 32}, {'a' * 32}")
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_AUDIT_PEPPER_PREVIOUS lists the same pepper twice" in str(excinfo.value)
    assert "a" * 32 not in _full_traceback(excinfo.value)


def _full_traceback(error: BaseException) -> str:
    return "".join(traceback.format_exception(error))


def test_traceback_of_a_field_error_shows_no_secret(monkeypatch):
    _set_required_env(monkeypatch, TOON_SESSION_SECRET="SUPERGEHEIM-te-kort")
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__suppress_context__ is True
    text = _full_traceback(excinfo.value)
    assert "TOON_SESSION_SECRET" in text
    assert "SUPERGEHEIM" not in text
    assert "ValidationError" not in text


def test_traceback_of_model_error_shows_no_settings_values(monkeypatch):
    _set_required_env(
        monkeypatch,
        TOON_AUDIT_PEPPER="PEPPERGEHEIM" + "y" * 32,
        TOON_OIDC_CLIENT_SECRET="super-geheim-waarde",
    )
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    text = _full_traceback(excinfo.value)
    assert "TOON_OIDC_CLIENT_SECRET" in text
    assert "super-geheim-waarde" not in text
    assert "PEPPERGEHEIM" not in text
    assert "input_value" not in text


def test_message_of_type_error_shows_no_value(monkeypatch):
    _set_required_env(monkeypatch, TOON_INGEST_MAX_BODY="GEHEIME-WAARDE")
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    text = _full_traceback(excinfo.value)
    assert "TOON_INGEST_MAX_BODY" in text
    assert "GEHEIME-WAARDE" not in text


def test_production_without_the_proxy_setting_refused(monkeypatch):
    """Both answers are valid, so neither can be the default: unset has to be
    refused, or a deployment behind a proxy silently records the proxy's
    address for every visitor."""
    _set_required_env(monkeypatch, TOON_ENVIRONMENT="productie")
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "BEHIND_PROXY" in str(excinfo.value)


def test_production_without_a_proxy_is_accepted(monkeypatch):
    _set_required_env(
        monkeypatch,
        TOON_ENVIRONMENT="productie",
        TOON_BEHIND_PROXY="false",
        TOON_OIDC_ISS_REQUIRED="true",
        TOON_BASE_URL="https://beheer.example.nl",
    )
    assert load_settings().behind_proxy is False


def test_production_without_iss_required_refused(monkeypatch):
    _set_required_env(
        monkeypatch,
        TOON_ENVIRONMENT="productie",
        TOON_BEHIND_PROXY="true",
    )
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "OIDC_ISS_REQUIRED" in str(excinfo.value)


def test_production_without_base_url_refused(monkeypatch):
    _set_required_env(
        monkeypatch,
        TOON_ENVIRONMENT="productie",
        TOON_BEHIND_PROXY="true",
        TOON_OIDC_ISS_REQUIRED="true",
    )
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "BASE_URL" in str(excinfo.value)


@pytest.mark.parametrize("value", ["beheer.toon.example", "/sites", "https://", "ftp://beheer.toon.example"])
def test_base_url_without_usable_origin_refused(monkeypatch, value):
    # origin_guard.normalise_origin needs a http(s) scheme and a hostname to
    # turn this into an origin; anything else must not pass validation and
    # fall through to the dev same-origin/localhost fallback unnoticed.
    _set_required_env(monkeypatch, TOON_BASE_URL=value)
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "BASE_URL" in str(excinfo.value)


@pytest.mark.parametrize(
    "value", ["https://beheer.toon.example", "http://beheer.toon.localhost:8080"]
)
def test_base_url_with_usable_origin_accepted(monkeypatch, value):
    _set_required_env(monkeypatch, TOON_BASE_URL=value)
    assert load_settings().base_url == value


def test_without_content_base_url_refused_in_dev_too(monkeypatch):
    """The content host is required everywhere, not only in production.

    A single-host fallback would put the interface and uploaded content on one
    origin; since the SPA sits on the root of the admin host, it would put
    them on one path space as well.
    """
    _set_required_env(monkeypatch)
    monkeypatch.delenv("TOON_CONTENT_BASE_URL")
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "CONTENT_BASE_URL" in str(excinfo.value)


def test_unknown_environment_value_refused(monkeypatch):
    _set_required_env(monkeypatch, TOON_ENVIRONMENT="staging")
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_ENVIRONMENT" in str(excinfo.value)
    for value in ("'dev'", "'productie'", "'preview'"):
        assert value in str(excinfo.value)


def test_dev_is_neither_hardened_nor_preview(monkeypatch):
    _set_required_env(monkeypatch)
    settings = load_settings()
    assert settings.hardened is False
    assert settings.is_preview is False


@pytest.mark.parametrize("value", ["", "toon.example", "/sites", "https://"])
def test_content_base_url_without_hostname_refused(monkeypatch, value):
    # The app derives the content host from this URL; without a hostname
    # every host comparison in the app would compare against the empty string.
    _set_required_env(monkeypatch, TOON_CONTENT_BASE_URL=value)
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "CONTENT_BASE_URL" in str(excinfo.value)


@pytest.mark.parametrize(
    ("url", "host"),
    [
        ("https://toon.example", "toon.example"),
        ("http://toon.localhost:8080", "toon.localhost"),
        ("https://TOON.example/sites/", "toon.example"),
    ],
)
def test_content_host_is_the_hostname_of_the_content_origin(monkeypatch, url, host):
    _set_required_env(monkeypatch, TOON_CONTENT_BASE_URL=url)
    assert load_settings().content_host == host


def test_operator_is_not_configured_by_default(monkeypatch):
    _set_required_env(monkeypatch)
    settings = load_settings()
    assert settings.operator_name == ""
    assert settings.operator_email == ""


def test_operator_name_and_email_are_read_and_stripped(monkeypatch):
    _set_required_env(
        monkeypatch,
        TOON_OPERATOR_NAME="  Digi Gilde \t",
        TOON_OPERATOR_EMAIL=" digigilde@rijksoverheid.nl\n",
    )
    settings = load_settings()
    assert settings.operator_name == "Digi Gilde"
    assert settings.operator_email == "digigilde@rijksoverheid.nl"


@pytest.mark.parametrize("value", ["", "   ", "\t\n"])
def test_operator_email_empty_after_stripping_is_not_configured(monkeypatch, value):
    _set_required_env(monkeypatch, TOON_OPERATOR_EMAIL=value)
    assert load_settings().operator_email == ""


@pytest.mark.parametrize(
    "value",
    [
        "digigilde@rijksoverheid.nl",
        "Digi.Gilde+toon@Rijksoverheid.NL",
        "beheer@localhost",
        "a" * 64 + "@" + "b" * 186 + ".nl",
    ],
)
def test_operator_email_plain_address_accepted(monkeypatch, value):
    _set_required_env(monkeypatch, TOON_OPERATOR_EMAIL=value)
    assert load_settings().operator_email == value


@pytest.mark.parametrize(
    "value",
    [
        "digigilde",
        "@rijksoverheid.nl",
        "digigilde@",
        "digi@gilde@rijksoverheid.nl",
        "digi gilde@rijksoverheid.nl",
        "digigilde@rijksoverheid.nl\nBcc: iemand@example.org",
        "digigilde@rijks\toverheid.nl",
        "digigilde\u00a0@rijksoverheid.nl",
        "\u202edigigilde@rijksoverheid.nl",
        "digi\x07gilde@rijksoverheid.nl",
        "<digigilde@rijksoverheid.nl>",
        "Digi Gilde <digigilde@rijksoverheid.nl>",
        '"digi gilde"@rijksoverheid.nl',
        "digigilde@rijksoverheid.nl,iemand@example.org",
        "digigilde@rijksoverheid.nl;iemand@example.org",
        "digigilde@rijksoverheid.nl?subject=hoi",
        "digigilde@rijksoverheid.nl&cc=iemand@example.org",
        "digigilde@rijksoverheid.nl#x",
        "digi%40gilde@rijksoverheid.nl",
        "mailto:digigilde@rijksoverheid.nl",
        "a" * 64 + "@" + "b" * 187 + ".nl",
    ],
)
def test_operator_email_that_is_not_a_plain_address_refused(monkeypatch, value):
    # The SPA puts the address in a mailto: link: anything that would end,
    # extend or disguise that link stops the app at startup.
    _set_required_env(monkeypatch, TOON_OPERATOR_EMAIL=value)
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_OPERATOR_EMAIL" in str(excinfo.value)


def test_security_txt_ncsc_is_off_by_default(monkeypatch):
    _set_required_env(monkeypatch)
    assert load_settings().security_txt_ncsc is False


@pytest.mark.parametrize(("value", "expected"), [("true", True), ("false", False)])
def test_security_txt_ncsc_is_read_from_env(monkeypatch, value, expected):
    _set_required_env(monkeypatch, TOON_SECURITY_TXT_NCSC=value)
    assert load_settings().security_txt_ncsc is expected


def test_production_full_configured_loads(monkeypatch):
    _set_required_env(
        monkeypatch,
        TOON_ENVIRONMENT="productie",
        TOON_BEHIND_PROXY="true",
        TOON_OIDC_ISS_REQUIRED="true",
        TOON_BASE_URL="https://beheer.toon.example",
        TOON_CONTENT_BASE_URL="https://toon.example",
    )
    settings = load_settings()
    assert settings.environment == "productie"
    assert settings.base_url == "https://beheer.toon.example"
    assert settings.content_base_url == "https://toon.example"


def _production_env(monkeypatch, **overrides):
    _set_required_env(
        monkeypatch,
        **{
            "TOON_ENVIRONMENT": "productie",
            "TOON_BEHIND_PROXY": "true",
            "TOON_OIDC_ISS_REQUIRED": "true",
            "TOON_BASE_URL": "https://beheer.toon.example",
            **overrides,
        },
    )


def test_production_is_hardened_and_no_preview(monkeypatch):
    _production_env(monkeypatch)
    settings = load_settings()
    assert settings.hardened is True
    assert settings.is_preview is False


def test_preview_environment_is_accepted(monkeypatch):
    _production_env(monkeypatch, TOON_ENVIRONMENT="preview")
    settings = load_settings()
    assert settings.environment == "preview"
    assert settings.is_preview is True
    assert settings.hardened is True


@pytest.mark.parametrize(
    ("overrides", "unset", "named"),
    [
        ({}, "TOON_BEHIND_PROXY", "TOON_BEHIND_PROXY"),
        ({"TOON_OIDC_ISS_REQUIRED": "false"}, None, "TOON_OIDC_ISS_REQUIRED"),
        ({}, "TOON_BASE_URL", "TOON_BASE_URL"),
        ({"TOON_OIDC_ISSUER": "http://idp.example.org"}, None, "TOON_OIDC_ISSUER"),
        ({"TOON_OIDC_ISSUER": "https://127.0.0.1:8443/default"}, None, "TOON_OIDC_ISSUER"),
    ],
    ids=["proxy-setting", "iss-required", "base-url", "http-issuer", "loopback-issuer"],
)
def test_preview_is_held_to_every_production_requirement(monkeypatch, overrides, unset, named):
    """A preview runs pull request code on a public host: every check that
    keeps production from starting half-configured holds there too, and the
    refusal names the same variable as under productie."""
    for environment in ("productie", "preview"):
        _production_env(monkeypatch, TOON_ENVIRONMENT=environment, **overrides)
        if unset:
            monkeypatch.delenv(unset)
        with pytest.raises(ConfigurationError) as excinfo:
            load_settings()
        assert named in str(excinfo.value)
        assert f"TOON_ENVIRONMENT={environment}" in str(excinfo.value)


@pytest.mark.parametrize(
    "issuer",
    [
        "http://idp.example.org",
        "http://idp.example.org/realms/toon",
        "http://oidc.toon.localhost:8080/default",
    ],
)
def test_production_refuses_a_http_issuer(monkeypatch, issuer):
    _production_env(monkeypatch, TOON_OIDC_ISSUER=issuer)
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_OIDC_ISSUER" in str(excinfo.value)
    assert "https" in str(excinfo.value)


@pytest.mark.parametrize(
    "issuer",
    [
        "https://localhost/realms/toon",
        "https://oidc.toon.localhost:8080/default",
        "https://127.0.0.1:8443/default",
        "https://127.9.9.9/default",
        "https://[::1]:8443/default",
    ],
)
def test_production_refuses_a_loopback_issuer(monkeypatch, issuer):
    """An https issuer on loopback is the dev mock behind a tunnel, not an IdP:
    in production it would hand the whole login to whatever listens locally."""
    _production_env(monkeypatch, TOON_OIDC_ISSUER=issuer)
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_OIDC_ISSUER" in str(excinfo.value)
    assert "hostname" in str(excinfo.value)


@pytest.mark.parametrize(
    "issuer",
    ["https://idp.example.org", "https://idp.example.org/realms/toon", "https://IDP.example.org"],
)
def test_production_accepts_a_https_issuer_on_a_real_host(monkeypatch, issuer):
    _production_env(monkeypatch, TOON_OIDC_ISSUER=issuer)
    assert load_settings().oidc_issuer == issuer


def test_production_checks_the_issuer_derived_from_the_zad_discovery_url(monkeypatch):
    """On ZAD the issuer comes from OIDC_DISCOVERY_URL; the check has to see
    that value, not the empty TOON_OIDC_ISSUER it started from."""
    _production_env(monkeypatch, TOON_OIDC_ISSUER="")
    monkeypatch.setenv(
        "OIDC_DISCOVERY_URL",
        "http://keycloak.zad.local/realms/toon/.well-known/openid-configuration",
    )
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_OIDC_ISSUER" in str(excinfo.value)


@pytest.mark.parametrize(
    "issuer",
    ["http://oidc.toon.localhost:8080/default", "http://localhost:8081/default"],
)
def test_dev_keeps_accepting_the_http_mock_issuer(monkeypatch, issuer):
    _set_required_env(monkeypatch, TOON_OIDC_ISSUER=issuer)
    assert load_settings().oidc_issuer == issuer


def test_spa_path_from_env(monkeypatch):
    _set_required_env(monkeypatch, TOON_SPA_PATH="/app/spa")
    assert load_settings().spa_path == Path("/app/spa")


class TestOidcClientAuth:
    def test_default_is_private_key_jwt(self, monkeypatch):
        _set_required_env(monkeypatch)
        settings = load_settings()
        assert settings.oidc_client_auth == "private_key_jwt"
        assert settings.oidc_client_secret == ""

    @pytest.mark.parametrize("method_", ["client_secret_post", "client_secret_basic"])
    def test_client_secret_methods_load_with_secret(self, monkeypatch, method_):
        _set_required_env(
            monkeypatch,
            TOON_OIDC_CLIENT_AUTH=method_,
            TOON_OIDC_CLIENT_PRIVATE_JWK="",
            TOON_OIDC_CLIENT_SECRET="geheim-123",
        )
        settings = load_settings()
        assert settings.oidc_client_auth == method_
        assert settings.oidc_client_secret == "geheim-123"

    def test_unknown_method_refused(self, monkeypatch):
        _set_required_env(monkeypatch, TOON_OIDC_CLIENT_AUTH="client_secret_jwt")
        with pytest.raises(ConfigurationError) as excinfo:
            load_settings()
        assert "TOON_OIDC_CLIENT_AUTH" in str(excinfo.value)

    def test_private_key_jwt_without_jwk_refused(self, monkeypatch):
        _set_required_env(monkeypatch, TOON_OIDC_CLIENT_PRIVATE_JWK="")
        with pytest.raises(ConfigurationError) as excinfo:
            load_settings()
        assert "TOON_OIDC_CLIENT_PRIVATE_JWK" in str(excinfo.value)

    def test_private_key_jwt_with_secret_refused_without_secret_value_in_message(self, monkeypatch):
        _set_required_env(monkeypatch, TOON_OIDC_CLIENT_SECRET="super-geheim-waarde")
        with pytest.raises(ConfigurationError) as excinfo:
            load_settings()
        message = str(excinfo.value)
        assert "TOON_OIDC_CLIENT_SECRET" in message
        assert "super-geheim-waarde" not in message

    @pytest.mark.parametrize("method_", ["client_secret_post", "client_secret_basic"])
    def test_client_secret_method_without_secret_refused(self, monkeypatch, method_):
        _set_required_env(
            monkeypatch, TOON_OIDC_CLIENT_AUTH=method_, TOON_OIDC_CLIENT_PRIVATE_JWK=""
        )
        with pytest.raises(ConfigurationError) as excinfo:
            load_settings()
        assert "TOON_OIDC_CLIENT_SECRET" in str(excinfo.value)

    def test_client_secret_method_with_jwk_refused_without_key_in_message(self, monkeypatch):
        _set_required_env(
            monkeypatch,
            TOON_OIDC_CLIENT_AUTH="client_secret_post",
            TOON_OIDC_CLIENT_PRIVATE_JWK='{"kty": "RSA", "d": "prive-exponent"}',
            TOON_OIDC_CLIENT_SECRET="geheim-123",
        )
        with pytest.raises(ConfigurationError) as excinfo:
            load_settings()
        message = str(excinfo.value)
        assert "TOON_OIDC_CLIENT_PRIVATE_JWK" in message
        assert "prive-exponent" not in message
        assert "geheim-123" not in message


class TestRequiredAcr:
    def test_missing_is_empty(self, monkeypatch):
        _set_required_env(monkeypatch)
        monkeypatch.delenv("TOON_OIDC_REQUIRED_ACR")
        assert load_settings().oidc_required_acr == ""

    def test_empty_in_dev_loads(self, monkeypatch):
        _set_required_env(monkeypatch, TOON_OIDC_REQUIRED_ACR="")
        assert load_settings().oidc_required_acr == ""

    def test_empty_in_production_loads(self, monkeypatch):
        _set_required_env(
            monkeypatch,
            TOON_OIDC_REQUIRED_ACR="",
            TOON_ENVIRONMENT="productie",
            TOON_BEHIND_PROXY="true",
            TOON_OIDC_ISS_REQUIRED="true",
            TOON_BASE_URL="https://beheer.toon.example",
            TOON_CONTENT_BASE_URL="https://toon.example",
        )
        settings = load_settings()
        assert settings.environment == "productie"
        assert settings.oidc_required_acr == ""

    def test_other_production_requirements_stay_fail_fast_on_empty_acr(self, monkeypatch):
        _set_required_env(
            monkeypatch,
            TOON_OIDC_REQUIRED_ACR="",
            TOON_ENVIRONMENT="productie",
            TOON_BEHIND_PROXY="true",
            TOON_BASE_URL="https://beheer.toon.example",
            TOON_CONTENT_BASE_URL="https://toon.example",
        )
        with pytest.raises(ConfigurationError) as excinfo:
            load_settings()
        assert "OIDC_ISS_REQUIRED" in str(excinfo.value)


class TestZadSourceMapping:
    """The ZAD Keycloak service injects OIDC_DISCOVERY_URL, OIDC_CLIENT_ID and
    OIDC_CLIENT_SECRET (without a prefix)."""

    DISCOVERY_URL = "https://keycloak.rijksapp.nl/realms/toon/.well-known/openid-configuration"

    def _set_zad_env(self, monkeypatch, **overrides):
        values = {
            "TOON_DB_URL": "postgresql+asyncpg://gebruiker:wachtwoord@localhost/toon",
            "TOON_CONTENT_ROOT": "/var/lib/toon/content",
            "TOON_SESSION_SECRET": "x" * 32,
            "TOON_AUDIT_PEPPER": "y" * 32,
            "TOON_AUDIT_IP_KEY": base64.b64encode(b"z" * 32).decode(),
            "TOON_OIDC_CLIENT_AUTH": "client_secret_post",
            "TOON_CONTENT_BASE_URL": "https://toon.example",
            "TOON_ENVIRONMENT": "dev",
            "OIDC_DISCOVERY_URL": self.DISCOVERY_URL,
            "OIDC_CLIENT_ID": "toon-prd",
            "OIDC_CLIENT_SECRET": "zad-geheim",
        }
        values.update(overrides)
        for key, value in values.items():
            monkeypatch.setenv(key, value)

    def test_zad_variables_fill_the_oidc_settings(self, monkeypatch):
        self._set_zad_env(monkeypatch)
        settings = load_settings()
        assert settings.oidc_issuer == "https://keycloak.rijksapp.nl/realms/toon"
        assert settings.oidc_client_id == "toon-prd"
        assert settings.oidc_client_secret == "zad-geheim"
        assert settings.oidc_client_auth == "client_secret_post"

    def test_toon_variables_go_for_zad_variables(self, monkeypatch):
        self._set_zad_env(
            monkeypatch,
            TOON_OIDC_ISSUER="https://idp.example.org",
            TOON_OIDC_CLIENT_ID="toon-eigen",
            TOON_OIDC_CLIENT_SECRET="eigen-geheim",
        )
        settings = load_settings()
        assert settings.oidc_issuer == "https://idp.example.org"
        assert settings.oidc_client_id == "toon-eigen"
        assert settings.oidc_client_secret == "eigen-geheim"

    def test_the_old_variables_do_not_go_for_zad_variables(self, monkeypatch):
        self._set_zad_env(
            monkeypatch,
            PLAK_OIDC_ISSUER="https://old-idp.example.org",
            PLAK_OIDC_CLIENT_ID="old-client",
            PLAK_OIDC_CLIENT_SECRET="old-secret",
        )
        settings = load_settings()
        assert settings.oidc_issuer == "https://keycloak.rijksapp.nl/realms/toon"
        assert settings.oidc_client_id == "toon-prd"
        assert settings.oidc_client_secret == "zad-geheim"

    def test_zad_secret_not_taken_over_under_private_key_jwt(self, monkeypatch):
        self._set_zad_env(
            monkeypatch,
            TOON_OIDC_CLIENT_AUTH="private_key_jwt",
            TOON_OIDC_CLIENT_PRIVATE_JWK='{"kty": "RSA"}',
        )
        settings = load_settings()
        assert settings.oidc_client_auth == "private_key_jwt"
        assert settings.oidc_client_secret == ""
        assert settings.oidc_issuer == "https://keycloak.rijksapp.nl/realms/toon"

    def test_without_zad_and_without_toon_issuer_refused(self, monkeypatch):
        self._set_zad_env(monkeypatch)
        monkeypatch.delenv("OIDC_DISCOVERY_URL")
        with pytest.raises(ConfigurationError) as excinfo:
            load_settings()
        assert "TOON_OIDC_ISSUER" in str(excinfo.value)

    def test_without_zad_and_without_toon_client_id_refused(self, monkeypatch):
        self._set_zad_env(monkeypatch)
        monkeypatch.delenv("OIDC_CLIENT_ID")
        with pytest.raises(ConfigurationError) as excinfo:
            load_settings()
        assert "TOON_OIDC_CLIENT_ID" in str(excinfo.value)

    def test_discovery_url_without_well_known_suffix_refused(self, monkeypatch):
        self._set_zad_env(monkeypatch, OIDC_DISCOVERY_URL="https://keycloak.rijksapp.nl/realms/toon")
        with pytest.raises(ConfigurationError) as excinfo:
            load_settings()
        message = str(excinfo.value)
        assert "OIDC_DISCOVERY_URL" in message
        assert "TOON_OIDC_ISSUER" in message


# --- The old PLAK_ names are no longer read -------------------------------------------


class TestOldPrefixIsNotRead:
    # Name, attribute, a value under the old name, what the setting holds without it.
    SETTINGS = (
        ("OPERATOR_NAME", "operator_name", "Old Operator", ""),
        ("SITE_MAX_BYTES", "site_max_bytes", "1000", 500 * 1024 * 1024),
        ("BEHIND_PROXY", "behind_proxy", "true", None),
        ("SPA_PATH", "spa_path", "/old/spa", Path("../frontend/dist")),
        ("BASE_URL", "base_url", "https://old.example.org", None),
        ("AUDIT_PEPPER_PREVIOUS", "audit_pepper_previous", "o" * 32, ""),
        ("AUDIT_IP_KEY_PREVIOUS", "audit_ip_key_previous", _ip_key("o"), ""),
    )

    def test_a_deployment_with_only_the_old_names_does_not_start(self, monkeypatch):
        """The required settings under the PLAK_ names alone, as from before the
        rename. The refusal names what to set, and shows none of those values."""
        _set_required_env(monkeypatch)
        for key in [key for key in os.environ if key.startswith("TOON_")]:
            monkeypatch.setenv("PLAK_" + key.removeprefix("TOON_"), os.environ[key])
            monkeypatch.delenv(key)
        with pytest.raises(ConfigurationError) as excinfo:
            load_settings()
        message = str(excinfo.value)
        for name in (
            "TOON_DB_URL",
            "TOON_CONTENT_ROOT",
            "TOON_SESSION_SECRET",
            "TOON_AUDIT_PEPPER",
            "TOON_AUDIT_IP_KEY",
            "TOON_CONTENT_BASE_URL",
        ):
            assert f"{name}: Field required" in message
        assert "PLAK_" not in message
        text = _full_traceback(excinfo.value)
        for value in ("wachtwoord", "x" * 32, "y" * 32, _ip_key("z")):
            assert value not in text

    @pytest.mark.parametrize(
        "name", ["DB_URL", "CONTENT_ROOT", "SESSION_SECRET", "AUDIT_PEPPER", "AUDIT_IP_KEY", "CONTENT_BASE_URL"]
    )
    def test_a_required_setting_under_the_old_name_alone_is_refused(self, monkeypatch, name):
        _set_required_env(monkeypatch)
        monkeypatch.setenv(f"PLAK_{name}", os.environ[f"TOON_{name}"])
        monkeypatch.delenv(f"TOON_{name}")
        with pytest.raises(ConfigurationError) as excinfo:
            load_settings()
        assert f"TOON_{name}: Field required" in str(excinfo.value)
        assert "PLAK_" not in str(excinfo.value)

    @pytest.mark.parametrize(("name", "attribute", "old", "without_it"), SETTINGS)
    def test_an_optional_setting_under_the_old_name_is_not_read(self, monkeypatch, name, attribute, old, without_it):
        _set_required_env(monkeypatch, **{f"PLAK_{name}": old})
        assert getattr(load_settings(), attribute) == without_it

    @pytest.mark.parametrize(
        "old_values",
        [
            {"PLAK_AUDIT_PEPPER_PREVIOUS": "too-short"},
            {"PLAK_AUDIT_IP_KEY_PREVIOUS": "not-base64!!!"},
            {"PLAK_INGEST_MAX_BODY": "not-a-number"},
            {"PLAK_BASE_URL": "not-a-url"},
            {"PLAK_OPERATOR_EMAIL": "not-an-address"},
            {"PLAK_OIDC_CLIENT_AUTH": "unknown"},
        ],
        ids=["previous-pepper", "previous-key", "not-a-number", "base-url", "operator-email", "client-auth"],
    )
    def test_a_bad_value_under_the_old_name_is_not_read_so_not_refused(self, monkeypatch, old_values):
        _set_required_env(monkeypatch, **old_values)
        settings = load_settings()
        assert settings.audit_peppers == ("y" * 32,)
        assert settings.audit_ip_keys_previous_bytes == ()

    def test_the_old_names_do_not_lift_a_production_requirement(self, monkeypatch):
        """TOON_ENVIRONMENT is what says dev: without it the app is in production,
        whatever the old names say."""
        _set_required_env(
            monkeypatch,
            PLAK_ENVIRONMENT="dev",
            PLAK_BEHIND_PROXY="false",
            PLAK_OIDC_ISS_REQUIRED="true",
            PLAK_BASE_URL="https://old.example.org",
        )
        monkeypatch.delenv("TOON_ENVIRONMENT")
        with pytest.raises(ConfigurationError) as excinfo:
            load_settings()
        assert "TOON_BEHIND_PROXY is required" in str(excinfo.value)

    def test_an_old_name_in_lower_case_is_not_read_where_a_new_one_is(self, monkeypatch):
        """pydantic-settings matches a variable whatever its case."""
        _set_required_env(monkeypatch, plak_operator_name="Old Operator", toon_site_max_bytes="2000")
        settings = load_settings()
        assert settings.operator_name == ""
        assert settings.site_max_bytes == 2000


@pytest.mark.parametrize(
    "pepper",
    [
        "  a pepper, with a comma and spaces around it  ",
        "," * 32,
        " " * 32,
        "\t\n" * 16,
        "é" * 16,
        "'a pepper in quotes, of 32 bytes or more'",
        '{"looks": "like JSON, but is a pepper"}',
    ],
)
def test_any_value_of_32_bytes_works_as_the_pepper(monkeypatch, pepper):
    """Taken verbatim: read any other way, a pepper with a comma or outer
    whitespace would change every pseudonym it ever made."""
    _set_required_env(monkeypatch, TOON_AUDIT_PEPPER=pepper)
    settings = load_settings()
    assert settings.audit_pepper == pepper
    assert settings.audit_peppers == (pepper,)


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("TOON_SESSION_SECRET", "a-secret-too-short"),
        ("TOON_AUDIT_PEPPER", "a-secret-too-short"),
        ("TOON_AUDIT_PEPPER_PREVIOUS", "a-secret-too-short"),
        ("TOON_AUDIT_IP_KEY", "a-secret-not-base64"),
        ("TOON_AUDIT_IP_KEY_PREVIOUS", "a-secret-not-base64"),
    ],
)
def test_a_bad_secret_is_refused_without_showing_it(monkeypatch, variable, value):
    _set_required_env(monkeypatch, **{variable: value})
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert variable in str(excinfo.value)
    assert value not in _full_traceback(excinfo.value)


@pytest.mark.parametrize(
    ("overrides", "refusal"),
    [
        ({"TOON_AUDIT_PEPPER": "x" * 32}, "TOON_AUDIT_PEPPER must differ from TOON_SESSION_SECRET"),
        ({"TOON_SESSION_SECRET": "y" * 32}, "TOON_AUDIT_PEPPER must differ from TOON_SESSION_SECRET"),
        (
            {"TOON_AUDIT_PEPPER": _ip_key("z")},
            "TOON_AUDIT_IP_KEY must differ from TOON_SESSION_SECRET and TOON_AUDIT_PEPPER",
        ),
        (
            {"TOON_SESSION_SECRET": _ip_key("z")},
            "TOON_AUDIT_IP_KEY must differ from TOON_SESSION_SECRET and TOON_AUDIT_PEPPER",
        ),
    ],
    ids=["pepper-is-session-secret", "session-secret-is-pepper", "pepper-is-ip-key", "session-secret-is-ip-key"],
)
def test_two_secrets_with_one_value_are_refused_without_showing_it(monkeypatch, overrides, refusal):
    _set_required_env(monkeypatch, **overrides)
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert refusal in str(excinfo.value)
    for value in overrides.values():
        assert value not in _full_traceback(excinfo.value)


def test_a_field_read_by_its_alias_is_not_read_under_the_prefix(monkeypatch):
    _set_required_env(monkeypatch, TOON_ZAD_OIDC_CLIENT_ID="a-client")
    assert load_settings().zad_oidc_client_id == ""


_NO_CHAINS = checkpoint.Checkpoint(taken_at=datetime(2026, 11, 1, tzinfo=UTC), heads=())
_AUDIT_JOBS = pytest.mark.parametrize(
    ("module", "job", "result", "run"),
    [
        (chain, "verify", [], chain.main),
        (checkpoint, "collect", _NO_CHAINS, lambda: checkpoint.main([])),
        (retention, "purge", 0, retention.main),
    ],
    ids=["chain", "checkpoint", "retention"],
)


def _record_dsn(monkeypatch, module, job, result) -> list[str]:
    seen: list[str] = []

    async def recording_job(dsn: str):
        seen.append(dsn)
        return result

    monkeypatch.setattr(module, job, recording_job)
    if module is retention:

        async def no_hold(dsn: str) -> None:
            assert dsn == "new"

        monkeypatch.setattr(retention, "hold_started_at", no_hold)
    return seen


@_AUDIT_JOBS
def test_an_audit_job_reads_the_new_database_url(monkeypatch, module, job, result, run):
    seen = _record_dsn(monkeypatch, module, job, result)
    monkeypatch.setenv("TOON_DB_URL", "new")
    assert run() == 0
    assert seen == ["new"]


@_AUDIT_JOBS
@pytest.mark.parametrize(
    "environment",
    [{}, {"TOON_DB_URL": ""}, {"PLAK_DB_URL": "old"}, {"TOON_DB_URL": "", "PLAK_DB_URL": "old"}],
    ids=["neither-name", "empty-new-value", "old-name-alone", "empty-new-value-beside-the-old-name"],
)
def test_an_audit_job_without_a_database_url_refuses_and_names_the_new_one(
    monkeypatch, caplog, module, job, result, run, environment
):
    seen = _record_dsn(monkeypatch, module, job, result)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    assert run() == 1
    assert seen == []
    assert "TOON_DB_URL is not set" in caplog.text


# -- Notifications of new feedback --------------------------------------------

ADMIN = "https://beheer.toon.example"


def test_notifications_are_off_and_batched_by_default(monkeypatch):
    """No SMTP host is no email, no hosts is no Mattermost; email waits ten
    minutes for more items, Mattermost posts each item at once."""
    _set_required_env(monkeypatch)
    settings = load_settings()
    assert settings.email_available is False
    assert settings.webhook_servers == frozenset()
    assert settings.smtp_tls == "starttls"
    assert settings.smtp_port_effective == 587
    assert settings.feedback_email_window_minutes == 10
    assert settings.feedback_mattermost_window_minutes == 10
    assert settings.feedback_email_daily_max == 950


def test_smtp_comes_from_the_zad_variables(monkeypatch):
    _set_required_env(monkeypatch, TOON_BASE_URL=ADMIN)
    for name, value in (
        ("SMTP_HOST", "relay.mail.svc"),
        ("SMTP_PORT", "587"),
        ("SMTP_USERNAME", "project-toon"),
        ("SMTP_PASSWORD", "relay-password"),
        ("SMTP_FROM", "noreply-rijksapp+toon@rijksoverheid.nl"),
    ):
        monkeypatch.setenv(name, value)
    settings = load_settings()
    assert settings.email_available is True
    assert (settings.smtp_host, settings.smtp_port_effective) == ("relay.mail.svc", 587)
    assert (settings.smtp_username, settings.smtp_password) == ("project-toon", "relay-password")
    assert settings.smtp_from == "noreply-rijksapp+toon@rijksoverheid.nl"


def test_a_toon_smtp_setting_beats_its_zad_variable(monkeypatch):
    _set_required_env(
        monkeypatch,
        TOON_BASE_URL=ADMIN,
        TOON_SMTP_HOST="smtp.example.org",
        TOON_SMTP_PORT="2525",
        TOON_SMTP_FROM="toon@example.org",
        TOON_SMTP_TLS="none",
    )
    monkeypatch.setenv("SMTP_HOST", "relay.mail.svc")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_FROM", "noreply@rijksoverheid.nl")
    settings = load_settings()
    assert (settings.smtp_host, settings.smtp_port_effective, settings.smtp_from) == (
        "smtp.example.org",
        2525,
        "toon@example.org",
    )
    assert settings.smtp_tls == "none"


def test_the_account_of_the_zad_relay_never_goes_to_another_server(monkeypatch):
    """The SMTP_ variables describe one relay: with a host of our own none of
    them counts, the port and the sender included."""
    _set_required_env(
        monkeypatch, TOON_BASE_URL=ADMIN, TOON_SMTP_HOST="smtp.example.org", TOON_SMTP_FROM="toon@example.org"
    )
    for name, value in (
        ("SMTP_HOST", "relay.mail.svc"),
        ("SMTP_PORT", "2525"),
        ("SMTP_USERNAME", "project-toon"),
        ("SMTP_PASSWORD", "relay-password"),
    ):
        monkeypatch.setenv(name, value)
    settings = load_settings()
    assert (settings.smtp_username, settings.smtp_password) == ("", "")
    assert (settings.smtp_host, settings.smtp_port_effective) == ("smtp.example.org", 587)


def test_an_account_of_our_own_replaces_the_one_of_the_zad_relay_whole(monkeypatch):
    _set_required_env(
        monkeypatch,
        TOON_BASE_URL=ADMIN,
        TOON_SMTP_USERNAME="toon",
        TOON_SMTP_PASSWORD="own-password",
        TOON_SMTP_PORT="2525",
    )
    for name, value in (
        ("SMTP_HOST", "relay.mail.svc"),
        ("SMTP_PORT", "587"),
        ("SMTP_USERNAME", "project-toon"),
        ("SMTP_PASSWORD", "relay-password"),
        ("SMTP_FROM", "noreply@rijksoverheid.nl"),
    ):
        monkeypatch.setenv(name, value)
    settings = load_settings()
    assert (settings.smtp_username, settings.smtp_password) == ("toon", "own-password")
    assert (settings.smtp_host, settings.smtp_port_effective) == ("relay.mail.svc", 2525)


@pytest.mark.parametrize(
    ("overrides", "zad", "message"),
    [
        ({"TOON_SMTP_HOST": "smtp.example.org"}, {}, "TOON_SMTP_FROM is required"),
        (
            {"TOON_SMTP_USERNAME": "toon"},
            {"SMTP_HOST": "relay", "SMTP_FROM": "a@b.nl", "SMTP_USERNAME": "u", "SMTP_PASSWORD": "p"},
            "go together",
        ),
        ({"TOON_SMTP_HOST": "smtp.example.org"}, {"SMTP_FROM": "a@b.nl"}, "TOON_SMTP_FROM is required"),
        ({"TOON_SMTP_HOST": "smtp.example.org", "TOON_SMTP_FROM": "Toon <toon@example.org>"}, {}, "TOON_SMTP_FROM"),
        ({"TOON_SMTP_HOST": "smtp .example.org", "TOON_SMTP_FROM": "toon@example.org"}, {}, "TOON_SMTP_HOST"),
        (
            {"TOON_SMTP_HOST": "smtp.example.org", "TOON_SMTP_FROM": "toon@example.org", "TOON_SMTP_USERNAME": "u"},
            {},
            "go together",
        ),
        ({"TOON_SMTP_TLS": "ssl"}, {}, "TOON_SMTP_TLS"),
        ({}, {"SMTP_HOST": "relay", "SMTP_FROM": "a@b.nl", "SMTP_PORT": "submission"}, "SMTP_PORT is not a number"),
        ({}, {"SMTP_HOST": "relay", "SMTP_FROM": "a@b.nl", "SMTP_PORT": "70000"}, "SMTP_PORT is not a port"),
        ({"TOON_SMTP_PORT": "0"}, {}, "TOON_SMTP_PORT"),
    ],
)
def test_a_broken_smtp_setting_is_refused(monkeypatch, overrides, zad, message):
    _set_required_env(monkeypatch, TOON_BASE_URL=ADMIN, **overrides)
    for name, value in zad.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert message in str(excinfo.value)


def test_the_smtp_password_never_shows_in_a_refusal(monkeypatch):
    _set_required_env(
        monkeypatch,
        TOON_BASE_URL=ADMIN,
        TOON_SMTP_HOST="smtp.example.org",
        TOON_SMTP_FROM="not an address",
        TOON_SMTP_PASSWORD="hunter2-relay-secret",
        TOON_SMTP_USERNAME="toon",
    )
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "hunter2-relay-secret" not in str(excinfo.value)
    assert "hunter2-relay-secret" not in "".join(traceback.format_exception(excinfo.value))


def test_email_needs_the_admin_url_for_its_links(monkeypatch):
    _set_required_env(monkeypatch, TOON_SMTP_HOST="smtp.example.org", TOON_SMTP_FROM="toon@example.org")
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_BASE_URL is required with TOON_SMTP_HOST" in str(excinfo.value)


def test_webhooks_need_the_admin_url_for_their_links(monkeypatch):
    _set_required_env(monkeypatch, TOON_FEEDBACK_WEBHOOK_HOSTS="mattermost.example.org")
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_BASE_URL is required with TOON_FEEDBACK_WEBHOOK_HOSTS" in str(excinfo.value)


def test_webhook_hosts_are_hosts_with_an_optional_port(monkeypatch):
    _set_required_env(
        monkeypatch,
        TOON_BASE_URL=ADMIN,
        TOON_FEEDBACK_WEBHOOK_HOSTS=" Mattermost.Example.org , chat.example.org:8443,mattermost.example.org",
    )
    settings = load_settings()
    assert settings.webhook_servers == {
        WebhookServer("mattermost.example.org", 443),
        WebhookServer("chat.example.org", 8443),
    }
    assert settings.feedback_webhook_hosts == "mattermost.example.org,chat.example.org:8443"


@pytest.mark.parametrize(
    ("entry", "server"),
    [
        ("Example.org/chat", WebhookServer("example.org", 443, "/chat")),
        ("example.org/chat/", WebhookServer("example.org", 443, "/chat")),
        ("example.org/", WebhookServer("example.org", 443)),
        ("example.org:8443/Team/chat.v2", WebhookServer("example.org", 8443, "/Team/chat.v2")),
    ],
)
def test_a_webhook_host_can_have_the_path_of_the_server(monkeypatch, entry, server):
    _set_required_env(monkeypatch, TOON_BASE_URL=ADMIN, TOON_FEEDBACK_WEBHOOK_HOSTS=entry)
    assert load_settings().webhook_servers == {server}


@pytest.mark.parametrize(
    "path",
    [
        "/hooks", "/chat/hooks", "/chat/hooks/abc", "/..", "/chat/../x", "/.", "//chat", "/chat//x",
        "/a%2fb", "/a b", "/a?b", "/a#b", "/é",
    ],
)
def test_a_webhook_host_with_a_path_that_is_not_one_of_a_server_is_refused(monkeypatch, path):
    _set_required_env(monkeypatch, TOON_BASE_URL=ADMIN, TOON_FEEDBACK_WEBHOOK_HOSTS=f"example.org{path}")
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "is not that of a server, such as example.org/chat, without /hooks" in str(excinfo.value)


@pytest.mark.parametrize(
    "entry",
    [
        "10.0.0.1",
        "[::1]",
        "::1",
        "2130706433",
        "intranet.10",
        "x.0x7f",
        "https://mattermost.example.org",
        "mattermost.example.org/hooks",
        "mattermost.example.org:0",
        "mattermost.example.org:https",
        "-mattermost.example.org",
        "matter_most.example.org",
        "mattermöst.example.org",
    ],
)
def test_a_webhook_host_that_is_no_host_name_is_refused(monkeypatch, entry):
    _set_required_env(monkeypatch, TOON_BASE_URL=ADMIN, TOON_FEEDBACK_WEBHOOK_HOSTS=entry)
    with pytest.raises(ConfigurationError) as excinfo:
        load_settings()
    assert "TOON_FEEDBACK_WEBHOOK_HOSTS" in str(excinfo.value)
