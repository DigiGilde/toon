"""Configuration through environment variables (12-factor), prefix TOON_.

Fail-fast: missing or invalid required values produce a clear error
message naming the variable involved, instead of passing on the bare pydantic
ValidationError.

OIDC on ZAD: the ZAD Keycloak service injects `OIDC_DISCOVERY_URL`,
`OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET` (without a prefix) into the
container. Those serve as the source for `TOON_OIDC_ISSUER`,
`TOON_OIDC_CLIENT_ID` and `TOON_OIDC_CLIENT_SECRET` as long as the setting
itself is not set.
"""

from __future__ import annotations

import base64
import binascii
import ipaddress
import re
import unicodedata
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

from pydantic import Field, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from toon.audit.ip_crypto import _key_id

ENV_PREFIX = "TOON_"

MIN_SECRET_BYTES = 32
AUDIT_IP_KEY_BYTES = 32

OIDC_CLIENT_AUTH_METHODS = ("private_key_jwt", "client_secret_post", "client_secret_basic")
OIDC_DISCOVERY_SUFFIX = "/.well-known/openid-configuration"

OPERATOR_EMAIL_MAX_LENGTH = 254
# Besides whitespace and control or format characters: what would end the
# address inside the mailto: link the SPA builds from it, or add a second
# recipient or a header to that link.
_OPERATOR_EMAIL_FORBIDDEN = frozenset('<>"(),;:[]\\?&#%')


class ConfigurationError(RuntimeError):
    """Raised on missing or invalid configuration."""


def issuer_from_discovery_url(discovery_url: str) -> str:
    """OIDC Discovery 1.0 §4: discovery URL = issuer + /.well-known/openid-configuration."""
    if not discovery_url.endswith(OIDC_DISCOVERY_SUFFIX):
        raise ValueError(
            "OIDC_DISCOVERY_URL does not end in /.well-known/openid-configuration; "
            "set TOON_OIDC_ISSUER explicitly"
        )
    return discovery_url[: -len(OIDC_DISCOVERY_SUFFIX)]


def normalise_https_base_url(value: str, field_name: str) -> str:
    """`https://host[:port]`, lowercase and without trailing slash; anything
    with a path, query, fragment or credentials is refused."""
    parts = urlsplit(value.strip())
    try:
        port = parts.port
    except ValueError as error:
        raise ValueError(f"{field_name}: invalid port in {value.strip()!r}") from error
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError(f"{field_name}: {value.strip()!r} is not an https URL with a hostname")
    if parts.path not in ("", "/") or parts.query or parts.fragment or parts.username or parts.password:
        raise ValueError(f"{field_name}: {value.strip()!r} may only contain scheme and host")
    host = parts.hostname
    return f"https://{host}" if port in (None, 443) else f"https://{host}:{port}"


def is_loopback_host(host: str) -> bool:
    """`localhost`, any name under `.localhost` (RFC 6761 section 6.3) and the
    loopback IP ranges (127.0.0.0/8, ::1)."""
    host = host.strip("[]").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def normalise_operator_email(value: str) -> str:
    """A plain address `local@domain` without surrounding whitespace. Empty
    (not configured) stays empty."""
    address = value.strip()
    if not address:
        return ""
    local, _, domain = address.partition("@")
    if (
        len(address) > OPERATOR_EMAIL_MAX_LENGTH
        or not local
        or not domain
        or "@" in domain
        or any(
            char in _OPERATOR_EMAIL_FORBIDDEN or unicodedata.category(char)[0] in ("C", "Z") for char in address
        )
    ):
        raise ValueError(
            f"TOON_OPERATOR_EMAIL: {address!r} is not a plain e-mail address such as name@example.org"
        )
    return address


SMTP_TLS_MODES = ("starttls", "none")
SMTP_SUBMISSION_PORT = 587
HTTPS_PORT = 443
# A DNS name in ASCII: labels of letters, digits and hyphens. An
# internationalised name is given in its xn-- form.
_HOSTNAME = re.compile(r"(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*")


def is_ip_literal(host: str) -> bool:
    """An IPv4 or IPv6 address, bracketed or not, or a name whose last label
    is a number (`10.1`, `2130706433`, `0x7f.1`), which a resolver may read as
    an address. No top-level domain is a number."""
    bare = host.strip("[]").rstrip(".")
    try:
        ipaddress.ip_address(bare)
    except ValueError:
        last = bare.rsplit(".", 1)[-1].lower()
        return last.isdigit() or bool(re.fullmatch(r"0x[0-9a-f]*", last))
    return True


# The path of a Mattermost server that does not sit at the root of its host.
# No segment starts with a dot and nothing is percent-encoded, so it can only
# mean the one path it spells.
_SERVER_PATH = re.compile(r"(?:/[A-Za-z0-9_~-][A-Za-z0-9._~-]*)+")


class WebhookServer(NamedTuple):
    """A Mattermost server a webhook may point at. Without a `path` any path
    on the host will do."""

    host: str
    port: int
    path: str = ""

    def __str__(self) -> str:
        return (self.host if self.port == HTTPS_PORT else f"{self.host}:{self.port}") + self.path


def parse_webhook_server(entry: str) -> WebhookServer:
    """One entry of TOON_FEEDBACK_WEBHOOK_HOSTS: `host` or `host:port`, a DNS
    name and never an IP address, and the path of the server if it has one."""
    address, slash, rest = entry.strip().partition("/")
    host, colon, port_text = address.lower().partition(":")
    port = HTTPS_PORT
    if colon:
        if not port_text.isdigit() or not 1 <= int(port_text) <= 65535:
            raise ValueError(f"TOON_FEEDBACK_WEBHOOK_HOSTS: {entry.strip()!r} has no valid port")
        port = int(port_text)
    if is_ip_literal(host) or not _HOSTNAME.fullmatch(host):
        raise ValueError(
            f"TOON_FEEDBACK_WEBHOOK_HOSTS: {entry.strip()!r} is not a host name such as mattermost.example.org"
        )
    path = (slash + rest).rstrip("/")
    if path and (not _SERVER_PATH.fullmatch(path) or "hooks" in path.split("/")):
        raise ValueError(
            f"TOON_FEEDBACK_WEBHOOK_HOSTS: the path of {entry.strip()!r} is not that of a server, "
            "such as example.org/chat, without /hooks"
        )
    return WebhookServer(host, port, path)


def _comma_separated(value: str) -> list[str]:
    return [entry.strip() for entry in value.split(",") if entry.strip()]


def _decode_audit_ip_key(field_name: str, value: str) -> str:
    try:
        decoded = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValueError(f"{field_name} must be base64-encoded") from error
    if len(decoded) != AUDIT_IP_KEY_BYTES:
        raise ValueError(f"{field_name} must be the base64 encoding of {AUDIT_IP_KEY_BYTES} bytes")
    return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix=ENV_PREFIX, extra="ignore")

    db_url: str
    content_root: Path
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_auth: str = "private_key_jwt"
    oidc_client_private_jwk: str = ""
    oidc_client_secret: str = ""
    # Comma-separated list of accepted acr values; empty = no acr check (the
    # OidcClient logs that at startup, as a warning in production).
    oidc_required_acr: str = ""
    oidc_iss_required: bool = False
    # RP-initiated logout (OIDC RP-Initiated Logout 1.0). Off unless set: the
    # OP refuses a post_logout_redirect_uri that is not registered with it, and
    # the visitor then lands on an error page of the IdP.
    oidc_rp_logout: bool = False
    # Periodic re-validation of a browser session against the IdP
    # (auth/revalidation.py): at most one check per session per this many
    # seconds, 0 turns it off. It bounds how long someone blocked or removed
    # at the IdP keeps their Toon session.
    idp_recheck_seconds: int = Field(default=900, ge=0)
    # Injected by the ZAD Keycloak service; a validation_alias falls outside
    # env_prefix, so these are read without TOON_.
    zad_oidc_discovery_url: str = Field(default="", validation_alias="OIDC_DISCOVERY_URL")
    zad_oidc_client_id: str = Field(default="", validation_alias="OIDC_CLIENT_ID")
    zad_oidc_client_secret: str = Field(default="", validation_alias="OIDC_CLIENT_SECRET")
    bootstrap_admin_sub: str = ""
    session_secret: str
    audit_pepper: str
    # Only set while rotating TOON_AUDIT_PEPPER: the peppers it replaced,
    # newest first, comma-separated. Audit rows are never pseudonymised again,
    # so a row written under a previous pepper is only found while that pepper
    # is listed here. Every entry is stripped: a pepper that contains a comma
    # or starts or ends with whitespace cannot be listed.
    audit_pepper_previous: str = ""
    # Base64 of 32 random bytes (AES-256-GCM key, audit/ip_crypto.py): a
    # separate key from audit_pepper on purpose, so revealing a full IP and
    # pseudonymising an actor are two different secrets to compromise.
    audit_ip_key: str
    # Only set while rotating TOON_AUDIT_IP_KEY: the keys it replaced, newest
    # first, comma-separated, kept around long enough to still decrypt rows
    # written under them. Remove a key once nothing left needs revealing from
    # before its rotation.
    audit_ip_key_previous: str = ""
    audit_lookup_daily_limit: int = Field(default=25, ge=1, le=1000)
    # Fails closed: a deployment that forgets to set TOON_ENVIRONMENT refuses
    # to start (see _production_requirements below) instead of silently
    # skipping every production validator (trusted proxies, OIDC issuer
    # requirements, base url, https). dev/compose.yml sets TOON_ENVIRONMENT=
    # dev explicitly for local development. "preview" (a pull request preview
    # on ZAD) is held to every production requirement as well.
    environment: str = "productie"
    base_url: str | None = None
    # Two origins, always: the admin host and the content host are
    # separate origins, and the app derives the content host from this URL.
    # There is no single-host fallback: the SPA sits on the root of the admin
    # host, so one origin would put the interface and uploaded content
    # together. Dev compose, the ZAD deployment and production all set it. So:
    # required, everywhere.
    content_base_url: str
    # Whether a proxy stands in front of the pod, and thereby whether the last
    # X-Forwarded-For entry is the client address or the socket is (net.py).
    # None means nobody said; production refuses that, because either answer
    # can be the wrong one and neither fails loudly: without a proxy the header
    # is the client's to write, and behind one the socket is the proxy.
    behind_proxy: bool | None = None
    # Built admin SPA (Vite base /); by default relative to the
    # working directory of `just dev` (backend/). The app image sets this to
    # /app/spa.
    spa_path: Path = Path("../frontend/dist")
    # Per-bundle limits, sized for static sites on a small (1 GiB) content
    # volume. containers/nginx-dev/nginx.conf and the frontend's packing.ts
    # mirror them; the nginx body limit stays a little above ingest_max_body so
    # an oversized upload gets the app's 413 rather than nginx's.
    ingest_max_body: int = Field(default=100 * 1024 * 1024)
    ingest_max_file: int = Field(default=50 * 1024 * 1024)
    ingest_max_total: int = Field(default=200 * 1024 * 1024)
    ingest_max_files: int = Field(default=1000)
    ingest_max_depth: int = Field(default=10)
    # What every version of one site together may occupy on the content
    # volume; 0 turns the quota off. The per-bundle limits above bound one
    # deploy, this one bounds the history they leave behind: without it a
    # single site fills the volume by publishing often enough between two
    # nightly cleanups, or at all when a site keeps every live version.
    site_max_bytes: int = Field(default=500 * 1024 * 1024)
    # Previous live versions the nightly cleanup keeps besides the current live
    # one, for every site without a number of its own (sites.live_versions_kept);
    # older live versions go, row and files. 0 keeps every live version.
    live_versions_kept: int = Field(default=5, ge=0)
    # Free space the content volume must keep. A deploy is refused with a 503
    # before spooling when its declared size would cross it, and stopped (its
    # spool and work directory cleaned up) as soon as spooling or unpacking
    # would, rather than running the volume dry, which would take the serving
    # of every other site down with it. 0 turns the check off.
    storage_min_free_bytes: int = Field(default=100 * 1024 * 1024)

    # Forgejo instances whose Actions ID tokens are accepted for CI deploys,
    # comma-separated base URLs (https only). GitHub is always accepted.
    # Only these issuers are ever contacted: the token names its issuer, but
    # that claim only selects from this list.
    ci_forgejo_hosts: str = "https://code.overheid.nl"

    # The organisation that runs this installation, as people should read its
    # name, and the address where they reach it about privacy, accessibility
    # and questions. The public privacy and accessibility pages show both
    # (GET /-/api/v1/operator), and security.txt names the address as a
    # Contact. Empty means not configured.
    operator_name: str = ""
    operator_email: str = ""
    # Lists NCSC-NL's CVD routes in security.txt (preamble, Policy, Contact).
    # Only true for an installation inside the Dutch central government.
    security_txt_ncsc: bool = False

    # Site feedback. One screenshot. The widget API holds a whole request in
    # memory, so the ceiling stays low.
    feedback_screenshot_max_bytes: int = Field(default=2 * 1024 * 1024, ge=1, le=16 * 1024 * 1024)
    # Retention in days, for the nightly cleanup, where 0 keeps. A resolved item
    # goes this long after it was resolved and its screenshot sooner, an item
    # nobody resolved this long after it came in.
    feedback_resolved_retention_days: int = Field(default=90, ge=0, le=3650)
    feedback_screenshot_retention_days: int = Field(default=30, ge=0, le=3650)
    feedback_open_retention_days: int = Field(default=365, ge=0, le=3650)

    # Notifications of new site feedback (docs/design.md §16.16). Email goes
    # out over SMTP. On ZAD the platform service send-email injects
    # SMTP_HOST, SMTP_PORT, SMTP_USERNAME, SMTP_PASSWORD and SMTP_FROM
    # (without a prefix). They describe one relay, so they count only while
    # TOON_SMTP_HOST is not set, and the account only as a pair: a password
    # never goes to another server than the one it came with. No host: no
    # email at all.
    smtp_host: str = ""
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    # `starttls` refuses a server that does not offer STARTTLS or whose
    # certificate does not verify; there is no fallback to plain text. `none`
    # talks plain SMTP, for a relay inside the cluster that offers no TLS.
    smtp_tls: str = "starttls"
    zad_smtp_host: str = Field(default="", validation_alias="SMTP_HOST")
    zad_smtp_port: str = Field(default="", validation_alias="SMTP_PORT")
    zad_smtp_username: str = Field(default="", validation_alias="SMTP_USERNAME")
    zad_smtp_password: str = Field(default="", validation_alias="SMTP_PASSWORD")
    zad_smtp_from: str = Field(default="", validation_alias="SMTP_FROM")
    # At most this many notification emails per UTC day, counted across every
    # replica. ZAD lets a deployment send 1000 a day unless it asked for more.
    feedback_email_daily_max: int = Field(default=950, ge=1, le=100_000)
    # How long the first new item of a site waits for others before one
    # message carries them all; 0 sends a message per item.
    feedback_email_window_minutes: int = Field(default=10, ge=0, le=1440)
    feedback_mattermost_window_minutes: int = Field(default=10, ge=0, le=1440)
    # The hosts a Mattermost incoming webhook may point at, comma-separated,
    # each `host` (port 443) or `host:port`, matched exactly. Empty: no
    # webhooks, and the admin interface does not offer them.
    feedback_webhook_hosts: str = ""

    ratelimit_login_max: int = Field(default=10)
    ratelimit_login_window_s: int = Field(default=60)
    ratelimit_login_global_max: int = Field(default=1000)
    ratelimit_api_max: int = Field(default=60)
    ratelimit_api_window_s: int = Field(default=60)
    ratelimit_api_global_max: int = Field(default=5000)
    ratelimit_content_max: int = Field(default=600)
    ratelimit_content_window_s: int = Field(default=60)
    ratelimit_content_global_max: int = Field(default=20000)
    # Handing in the code of a secret link (serving/code_page.py): ten
    # attempts per quarter of an hour, per client IP here and per selector in
    # the route itself.
    ratelimit_code_max: int = Field(default=10)
    ratelimit_code_window_s: int = Field(default=900)
    ratelimit_code_global_max: int = Field(default=500)
    # Everything under /-/feedback/ on the content host: the widget, its API
    # and the pages around it. The widget's API calls send no cookies, so they
    # count per client IP. The consent, stop and show pages are top-level
    # navigations that carry the content anchor cookie when the visitor has
    # one, and then count per SSO sub, like every signed-in request. The
    # consent form posts from an opaque origin, which brings no Lax cookie
    # along, so that POST counts per client IP. A preflight counts like any
    # other request.
    ratelimit_feedback_max: int = Field(default=300, ge=1)
    ratelimit_feedback_window_s: int = Field(default=60, ge=1)
    ratelimit_feedback_global_max: int = Field(default=10000, ge=1)

    @field_validator("ci_forgejo_hosts")
    @classmethod
    def _ci_forgejo_hosts_valid(cls, value: str) -> str:
        hosts = [
            normalise_https_base_url(entry, "TOON_CI_FORGEJO_HOSTS") for entry in value.split(",") if entry.strip()
        ]
        return ",".join(dict.fromkeys(hosts))

    @field_validator("feedback_webhook_hosts")
    @classmethod
    def _feedback_webhook_hosts_valid(cls, value: str) -> str:
        return ",".join(dict.fromkeys(str(parse_webhook_server(entry)) for entry in _comma_separated(value)))

    @property
    def webhook_servers(self) -> frozenset[WebhookServer]:
        """The servers a webhook may point at; empty turns webhooks off."""
        return frozenset(parse_webhook_server(entry) for entry in _comma_separated(self.feedback_webhook_hosts))

    @field_validator("smtp_tls")
    @classmethod
    def _smtp_tls_valid(cls, value: str) -> str:
        if value not in SMTP_TLS_MODES:
            raise ValueError("TOON_SMTP_TLS must be one of " + ", ".join(SMTP_TLS_MODES))
        return value

    @model_validator(mode="after")
    def _smtp_source(self) -> Settings:
        """Takes the settings from ZAD's variables where TOON_SMTP_HOST names
        no server of its own, then holds the result together. Never names a
        password."""
        self.smtp_host = self.smtp_host.strip()
        if not self.smtp_host:
            self._smtp_from_zad()
        if not self.smtp_host:
            return self
        if any(char.isspace() or unicodedata.category(char)[0] == "C" for char in self.smtp_host):
            raise ValueError("TOON_SMTP_HOST holds whitespace or a control character")
        if not self.smtp_from.strip():
            raise ValueError("TOON_SMTP_FROM is required with TOON_SMTP_HOST (on ZAD, SMTP_FROM suffices)")
        try:
            self.smtp_from = normalise_operator_email(self.smtp_from)
        except ValueError:
            raise ValueError("TOON_SMTP_FROM is not a plain e-mail address such as name@example.org") from None
        if bool(self.smtp_username) != bool(self.smtp_password):
            raise ValueError("TOON_SMTP_USERNAME and TOON_SMTP_PASSWORD go together: set both or neither")
        if not self.base_url:
            raise ValueError("TOON_BASE_URL is required with TOON_SMTP_HOST: an email links to the admin host")
        return self

    def _smtp_from_zad(self) -> None:
        self.smtp_host = self.zad_smtp_host.strip()
        if not self.smtp_username and not self.smtp_password:
            self.smtp_username = self.zad_smtp_username
            self.smtp_password = self.zad_smtp_password
        self.smtp_from = self.smtp_from or self.zad_smtp_from
        if self.smtp_port is None and self.zad_smtp_port.strip():
            try:
                port = int(self.zad_smtp_port.strip())
            except ValueError:
                raise ValueError("SMTP_PORT is not a number; set TOON_SMTP_PORT explicitly") from None
            if not 1 <= port <= 65535:
                raise ValueError("SMTP_PORT is not a port number; set TOON_SMTP_PORT explicitly")
            self.smtp_port = port

    @model_validator(mode="after")
    def _webhooks_need_base_url(self) -> Settings:
        if self.feedback_webhook_hosts and not self.base_url:
            raise ValueError(
                "TOON_BASE_URL is required with TOON_FEEDBACK_WEBHOOK_HOSTS: a post links to the admin host"
            )
        return self

    @property
    def email_available(self) -> bool:
        """Whether this installation sends email about new feedback."""
        return bool(self.smtp_host)

    @property
    def smtp_port_effective(self) -> int:
        return self.smtp_port or SMTP_SUBMISSION_PORT

    @field_validator("operator_name")
    @classmethod
    def _operator_name_stripped(cls, value: str) -> str:
        return value.strip()

    @field_validator("operator_email")
    @classmethod
    def _operator_email_valid(cls, value: str) -> str:
        return normalise_operator_email(value)

    @property
    def forgejo_hosts(self) -> tuple[str, ...]:
        """The configured Forgejo base URLs, normalised (lowercase, no trailing slash)."""
        return tuple(host for host in self.ci_forgejo_hosts.split(",") if host)

    @field_validator("session_secret", "audit_pepper")
    @classmethod
    def _min_32_bytes(cls, value: str, info) -> str:
        if len(value.encode("utf-8")) < MIN_SECRET_BYTES:
            field_name = f"TOON_{info.field_name.upper()}"
            raise ValueError(f"{field_name} must be at least {MIN_SECRET_BYTES} bytes long")
        return value

    @field_validator("audit_ip_key")
    @classmethod
    def _audit_ip_key_valid(cls, value: str) -> str:
        return _decode_audit_ip_key("TOON_AUDIT_IP_KEY", value)

    @field_validator("audit_pepper_previous")
    @classmethod
    def _audit_pepper_previous_valid(cls, value: str) -> str:
        peppers = _comma_separated(value)
        if any(len(pepper.encode("utf-8")) < MIN_SECRET_BYTES for pepper in peppers):
            raise ValueError(
                f"every entry of TOON_AUDIT_PEPPER_PREVIOUS must be at least {MIN_SECRET_BYTES} bytes long"
            )
        if len(set(peppers)) < len(peppers):
            raise ValueError("TOON_AUDIT_PEPPER_PREVIOUS lists the same pepper twice")
        return ",".join(peppers)

    @field_validator("audit_ip_key_previous")
    @classmethod
    def _audit_ip_key_previous_valid(cls, value: str) -> str:
        keys = [
            _decode_audit_ip_key("every entry of TOON_AUDIT_IP_KEY_PREVIOUS", entry)
            for entry in _comma_separated(value)
        ]
        # Compared decoded: base64 ignores the unused bits of its last
        # character, so two spellings can carry the same key.
        if len({base64.b64decode(key) for key in keys}) < len(keys):
            raise ValueError("TOON_AUDIT_IP_KEY_PREVIOUS lists the same key twice")
        return ",".join(keys)

    @model_validator(mode="after")
    def _audit_pepper_distinct(self) -> Settings:
        if self.audit_pepper == self.session_secret:
            raise ValueError("TOON_AUDIT_PEPPER must differ from TOON_SESSION_SECRET")
        return self

    @model_validator(mode="after")
    def _audit_pepper_previous_distinct(self) -> Settings:
        previous = set(self.audit_peppers[1:])
        if self.audit_pepper in previous:
            raise ValueError("TOON_AUDIT_PEPPER_PREVIOUS must differ from TOON_AUDIT_PEPPER")
        if self.session_secret in previous:
            raise ValueError("TOON_AUDIT_PEPPER_PREVIOUS must differ from TOON_SESSION_SECRET")
        if previous & {self.audit_ip_key, *_comma_separated(self.audit_ip_key_previous)}:
            raise ValueError(
                "TOON_AUDIT_PEPPER_PREVIOUS must differ from TOON_AUDIT_IP_KEY and TOON_AUDIT_IP_KEY_PREVIOUS"
            )
        return self

    @model_validator(mode="after")
    def _audit_ip_key_distinct(self) -> Settings:
        other_secrets = (self.session_secret, self.audit_pepper)
        if self.audit_ip_key in other_secrets:
            raise ValueError(
                "TOON_AUDIT_IP_KEY must differ from TOON_SESSION_SECRET and TOON_AUDIT_PEPPER"
            )
        if self.audit_ip_key_bytes in self.audit_ip_keys_previous_bytes:
            raise ValueError("TOON_AUDIT_IP_KEY_PREVIOUS must differ from TOON_AUDIT_IP_KEY")
        if set(_comma_separated(self.audit_ip_key_previous)) & set(other_secrets):
            raise ValueError(
                "TOON_AUDIT_IP_KEY_PREVIOUS must differ from TOON_SESSION_SECRET and "
                "TOON_AUDIT_PEPPER"
            )
        # A row names its key by key id alone (audit/ip_crypto.py).
        keys = (self.audit_ip_key_bytes, *self.audit_ip_keys_previous_bytes)
        if len({_key_id(key) for key in keys}) < len(keys):
            raise ValueError(
                "TOON_AUDIT_IP_KEY and TOON_AUDIT_IP_KEY_PREVIOUS hold two keys with the same key id; "
                "generate a new TOON_AUDIT_IP_KEY"
            )
        return self

    @property
    def audit_peppers(self) -> tuple[str, ...]:
        """TOON_AUDIT_PEPPER first, then the previous peppers in their configured order."""
        return (self.audit_pepper, *_comma_separated(self.audit_pepper_previous))

    @property
    def audit_ip_key_bytes(self) -> bytes:
        return base64.b64decode(self.audit_ip_key)

    @property
    def audit_ip_keys_previous_bytes(self) -> tuple[bytes, ...]:
        return tuple(base64.b64decode(key) for key in _comma_separated(self.audit_ip_key_previous))

    @field_validator("base_url")
    @classmethod
    def _base_url_valid(cls, value: str | None) -> str | None:
        """Same condition origin_guard.normalise_origin needs to turn this
        into an origin (http(s) scheme, a hostname); a value it cannot use
        must not pass validation silently and fall into the dev fallback."""
        if value is None:
            return None
        parts = urlsplit(value.strip())
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError(f"TOON_BASE_URL: {value.strip()!r} is not an http(s) URL with a hostname")
        return value

    @field_validator("content_base_url")
    @classmethod
    def _content_base_url_with_host(cls, value: str) -> str:
        if not urlsplit(value).hostname:
            raise ValueError(
                "TOON_CONTENT_BASE_URL must be an absolute URL with a hostname, "
                "for example https://toon.example.org"
            )
        return value

    @property
    def content_host(self) -> str:
        """Hostname of the content origin, lowercase. The validator above
        guarantees the URL carries one."""
        return urlsplit(self.content_base_url).hostname or ""

    @field_validator("environment")
    @classmethod
    def _environment_valid(cls, value: str) -> str:
        if value not in ("dev", "productie", "preview"):
            raise ValueError("TOON_ENVIRONMENT must be 'dev', 'productie' or 'preview'")
        return value

    @property
    def hardened(self) -> bool:
        """Production and a preview: everything production enforces."""
        return self.environment in ("productie", "preview")

    @property
    def is_preview(self) -> bool:
        return self.environment == "preview"

    @field_validator("oidc_client_auth")
    @classmethod
    def _client_auth_valid(cls, value: str) -> str:
        if value not in OIDC_CLIENT_AUTH_METHODS:
            raise ValueError(
                "TOON_OIDC_CLIENT_AUTH must be one of "
                + ", ".join(OIDC_CLIENT_AUTH_METHODS)
            )
        return value

    @model_validator(mode="after")
    def _oidc_source_and_secrets(self) -> Settings:
        used_secret = self.oidc_client_auth != "private_key_jwt"

        if not self.oidc_issuer and self.zad_oidc_discovery_url:
            self.oidc_issuer = issuer_from_discovery_url(self.zad_oidc_discovery_url)
        if not self.oidc_client_id and self.zad_oidc_client_id:
            self.oidc_client_id = self.zad_oidc_client_id
        # The ZAD secret belongs to a client_secret method only; under
        # private_key_jwt it stays unused instead of raising an error.
        if used_secret and not self.oidc_client_secret and self.zad_oidc_client_secret:
            self.oidc_client_secret = self.zad_oidc_client_secret

        if not self.oidc_issuer:
            raise ValueError(
                "TOON_OIDC_ISSUER is required (on ZAD, OIDC_DISCOVERY_URL "
                "of the Keycloak service suffices)"
            )
        if not self.oidc_client_id:
            raise ValueError(
                "TOON_OIDC_CLIENT_ID is required (on ZAD, OIDC_CLIENT_ID "
                "of the Keycloak service suffices)"
            )

        method_ = self.oidc_client_auth
        if used_secret:
            if not self.oidc_client_secret:
                raise ValueError(
                    f"TOON_OIDC_CLIENT_SECRET is required with TOON_OIDC_CLIENT_AUTH={method_} "
                    "(on ZAD, OIDC_CLIENT_SECRET of the Keycloak service suffices)"
                )
            if self.oidc_client_private_jwk:
                raise ValueError(
                    "TOON_OIDC_CLIENT_PRIVATE_JWK is not used with "
                    f"TOON_OIDC_CLIENT_AUTH={method_}; remove the key or choose "
                    "private_key_jwt"
                )
        else:
            if not self.oidc_client_private_jwk:
                raise ValueError(
                    "TOON_OIDC_CLIENT_PRIVATE_JWK is required with "
                    "TOON_OIDC_CLIENT_AUTH=private_key_jwt"
                )
            if self.oidc_client_secret:
                raise ValueError(
                    "TOON_OIDC_CLIENT_SECRET is not used with TOON_OIDC_CLIENT_AUTH="
                    "private_key_jwt; remove the secret or choose client_secret_post "
                    "or client_secret_basic"
                )
        return self

    @model_validator(mode="after")
    def _production_requirements(self) -> Settings:
        if self.hardened:
            where = f"TOON_ENVIRONMENT={self.environment}"
            if self.behind_proxy is None:
                raise ValueError(
                    f"TOON_BEHIND_PROXY is required when {where}; "
                    "'false' means: no proxy in front"
                )
            if not self.oidc_iss_required:
                raise ValueError(
                    f"TOON_OIDC_ISS_REQUIRED must be 'true' when {where}"
                )
            if not self.base_url:
                raise ValueError(
                    f"TOON_BASE_URL is required when {where}"
                )
            # The issuer is already filled in by _oidc_source_and_secrets above,
            # whether it came from TOON_OIDC_ISSUER or from OIDC_DISCOVERY_URL.
            issuer = urlsplit(self.oidc_issuer)
            if issuer.scheme != "https":
                raise ValueError(
                    f"TOON_OIDC_ISSUER must be an https URL when {where}; "
                    "http is only for the dev mock"
                )
            if not issuer.hostname or is_loopback_host(issuer.hostname):
                raise ValueError(
                    f"TOON_OIDC_ISSUER must have a real hostname when {where}; "
                    "loopback and .localhost are only for the dev mock"
                )
        return self


def _field_name_from_location(location: tuple) -> str:
    if location:
        return f"TOON_{str(location[0]).upper()}"
    return "TOON_<unknown>"


def load_settings() -> Settings:
    """Loads the settings, or fails with a clear message."""
    try:
        return Settings()
    except ValidationError as error:
        messages = []
        for fields_error in error.errors():
            field_name = _field_name_from_location(fields_error.get("loc", ()))
            description_ = fields_error.get("msg", "invalid value")
            messages.append(f"{field_name}: {description_}")
        # Never render str(error) or chain the ValidationError (from None):
        # pydantic shows input_value in there and that can be a secret
        # (session_secret, audit_pepper, oidc_client_secret).
        details = "; ".join(messages) if messages else (
            f"{error.error_count()} validation error(s) without a field location"
        )
        raise ConfigurationError(f"Configuration error in environment variables: {details}") from None
