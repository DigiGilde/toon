"""The parts CI runs the backend suite in, side by side (.github/workflows/ci.yml).

TOON_TEST_PART picks one; without it everything runs, as locally. `rest` takes
every test file the other parts do not name, so a new file always runs
somewhere and never silently drops out of CI.
"""

from __future__ import annotations

PART_VAR = "TOON_TEST_PART"
REST = "rest"

NAMED: dict[str, frozenset[str]] = {
    # The access gate and what sits behind it: serving, ingest, deploys.
    "access": frozenset(
        {
            "test_access_gate.py",
            "test_cleanup_job.py",
            "test_code_page.py",
            "test_deploy_api.py",
            "test_front_door.py",
            "test_host_separation.py",
            "test_ingest_service.py",
            "test_key_stripping_matrix.py",
            "test_keys.py",
            "test_security_headers.py",
            "test_security_txt.py",
            "test_serving.py",
            "test_slug_namespace.py",
            "test_spa.py",
            "test_unpacker.py",
        }
    ),
    # Who someone is: OIDC, sessions, members, the CLI and CI tokens.
    "auth": frozenset(
        {
            "test_backchannel_logout.py",
            "test_ci_binding.py",
            "test_ci_providers.py",
            "test_ci_tokens.py",
            "test_ci_trust.py",
            "test_cli_api.py",
            "test_cli_creation.py",
            "test_cli_service.py",
            "test_members.py",
            "test_oidc.py",
            "test_session_archive.py",
            "test_session_revalidation.py",
            "test_sessions.py",
        }
    ),
    # The admin API and the audit log.
    "admin": frozenset(
        {
            "test_addresses_api.py",
            "test_admin_api.py",
            "test_audit.py",
            "test_audit_api.py",
            "test_audit_chain.py",
            "test_audit_checkpoint.py",
            "test_audit_ip.py",
            "test_audit_purge_hold.py",
            "test_audit_retention_job.py",
            "test_audit_vocabulary.py",
            "test_names_and_titles.py",
        }
    ),
    # The feedback widget, its API and its settings.
    "feedback": frozenset(
        {
            "test_feedback_admin_api.py",
            "test_feedback_api.py",
            "test_feedback_body.py",
            "test_feedback_consent.py",
            "test_feedback_counts_api.py",
            "test_feedback_editor.py",
            "test_feedback_images.py",
            "test_feedback_inject.py",
            "test_feedback_input.py",
            "test_feedback_matrix.py",
            "test_feedback_refusals.py",
            "test_feedback_seal.py",
            "test_feedback_token.py",
            "test_feedback_widget_bundle.py",
        }
    ),
}

PARTS = (*NAMED, REST)


def runs_in(part: str, filename: str) -> bool:
    if part == REST:
        return not any(filename in names for names in NAMED.values())
    return filename in NAMED[part]
