from __future__ import annotations

import sqlite3


# Keep this expression fixed for migration 32. Unusual historical metadata
# goes through the legacy reader because JSON1 and Python can resolve duplicate
# or escaped keys differently. The historical global lookup used SQLite LIKE,
# which folds ASCII case and treats the underscore in the key as a wildcard.
# Send other spellings through its original filter to preserve conservative
# late refusal on retained rows. Both standard writer formats use literal keys.
_REVIEW_DIGEST_V1 = """
CASE WHEN json_valid(metadata_json) THEN
    CASE WHEN json_type(metadata_json, '$.review_digest') = 'text'
         AND instr(metadata_json, '"review_digest"') > 0
         AND instr(substr(metadata_json, instr(metadata_json, '"review_digest"')
                    + length('"review_digest"')), '"review_digest"') = 0
         AND instr(metadata_json, char(92) || 'u') = 0
         AND lower(replace(metadata_json, '"review_digest"', ''))
             NOT GLOB '*"review?digest": "*'
    THEN lower(json_extract(metadata_json, '$.review_digest')) END
END
""".strip()

CHARACTER_REVIEW_RECEIPTS_V32_SQL = f"""
CREATE INDEX IF NOT EXISTS idx_auth_audit_character_review_receipt
    ON auth_audit_log (({_REVIEW_DIGEST_V1}), campaign_slug, character_slug, id)
    WHERE event_type = 'character_update_applied';
"""


def find_character_review_receipts(
    connection: sqlite3.Connection,
    review_digest: str,
    *,
    character_scope: tuple[str, str] | None = None,
) -> list[sqlite3.Row]:
    """Find audit candidates; the caller verifies their identity and outcome."""
    base = """
        SELECT id, actor_user_id, campaign_slug, character_slug, metadata_json
        FROM auth_audit_log
        WHERE event_type = 'character_update_applied'
    """
    if character_scope is None:
        # Guided Apply also treats matching, incomplete legacy rows as a reason
        # to refuse publication. Its late check spans every actor and Character.
        base += " AND metadata_json LIKE ?"
        legacy_parameters = (f'%"review_digest": "{review_digest}"%',)
        exact_parameters = (*legacy_parameters, review_digest)
    else:
        # Source Repair historically parsed candidates within this Character.
        base += " AND campaign_slug = ? AND character_slug = ?"
        exact_parameters = (*character_scope, review_digest)
        legacy_parameters = character_scope
    return connection.execute(
        f"{base} AND ({_REVIEW_DIGEST_V1}) = ?"
        f" UNION ALL {base} AND ({_REVIEW_DIGEST_V1}) IS NULL"
        " ORDER BY id",
        exact_parameters + legacy_parameters,
    ).fetchall()
