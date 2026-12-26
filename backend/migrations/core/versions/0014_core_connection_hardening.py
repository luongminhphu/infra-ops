"""connection hardening: drop password hints, stale test results and private keys left by older versions

Revision ID: 0014_core
Revises: 0013_core
Create Date: 2026-12-26 09:00:00
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014_core"
down_revision: str | None = "0013_core"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Certificate blocks only; a regex (no parsing) so the migration can never fail on bad stored data.
_PARAMS = {"cert": r"(-----BEGIN CERTIFICATE-----(?:[A-Za-z0-9+/=]|\s)*?-----END CERTIFICATE-----)"}

_STATEMENTS = [
    # Only long random tokens keep their last characters (same list as the connections service).
    "UPDATE core_credential SET hint = '' WHERE hint <> '' "
    "AND auth_type NOT IN ('api_key', 'oauth2_client_credentials', 'oauth2_refresh_token')",
    "UPDATE core_user_credential SET hint = '' WHERE hint <> '' "
    "AND auth_type NOT IN ('api_key', 'oauth2_client_credentials', 'oauth2_refresh_token')",
    # These connectors got stricter: an old "OK" must not survive for a profile that may now be refused.
    "UPDATE core_credential SET last_test_at = NULL, last_test_ok = NULL, last_test_result = NULL "
    "WHERE profile_id IN (SELECT id FROM core_connection_profile "
    "WHERE system_type IN ('active_directory', 'exchange', 'msgraph'))",
    # Keep only certificate blocks (a pasted private key must not stay in clear text).
    "UPDATE core_connection_profile SET config = jsonb_set(config, '{ca_bundle_pem}', to_jsonb(coalesce("
    "(SELECT string_agg(m[1], E'\\n') FROM regexp_matches(config->>'ca_bundle_pem', :cert, 'g') AS m), ''))) "
    "WHERE system_type IN ('active_directory', 'exchange') AND config->>'ca_bundle_pem' <> ''",
]
# verify_tls (exchange) and authority_host (msgraph) stay: the code ignores them and they show which secrets to rotate.


def scrub(connection: sa.Connection) -> None:
    exposed = connection.scalars(
        sa.text(
            "SELECT name FROM core_connection_profile WHERE config->>'ca_bundle_pem' LIKE '%PRIVATE KEY%'"
        )
    ).all()
    if exposed:
        logging.getLogger("alembic.runtime.migration").warning(
            "Private key removed from the CA field, rotate it (older audit entries / exports still hold it): %s",
            ", ".join(exposed),
        )
    for statement in _STATEMENTS:
        clause = sa.text(statement)
        connection.execute(clause, _PARAMS if ":cert" in statement else {})


def upgrade() -> None:
    scrub(op.get_bind())


def downgrade() -> None:
    pass  # the removed hints, results and config values cannot be restored
