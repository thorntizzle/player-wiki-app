"""Select audit inputs while leaving witness validation to the Character readers."""
from __future__ import annotations


def _filterable_text(alias: str) -> str:
    metadata = f"{alias}.metadata_json"
    # Keep storage that SQLite can read differently from the Python decoder.
    # The opening-bracket count also keeps deeply nested inputs for that decoder.
    return f"""
        typeof({alias}.actor_user_id) IN ('integer', 'null')
        AND typeof({metadata}) = 'text'
        AND {metadata} NOT GLOB '*[^ -~]*'
        AND instr({metadata}, char(0)) = 0
        AND (length(CAST({metadata} AS BLOB)) <= 512
             OR length({metadata}) - length(replace(replace({metadata}, '{{', ''), '[', '')) <= 512)
    """


_MANUAL_CANDIDATES = f"""
    SELECT event.actor_user_id, event.metadata_json FROM auth_audit_log AS event
    WHERE event.event_type = 'character_update_applied'
      AND event.campaign_slug = ? AND event.character_slug = ?
      AND CASE
        WHEN NOT ({_filterable_text('event')}) THEN 1
        WHEN substr(event.metadata_json, 1, 1) <> '{{' THEN 1
        WHEN instr(event.metadata_json, '"manual_authorization"') = 0
             AND instr(event.metadata_json, char(92) || 'u') = 0 THEN 0
        WHEN NOT json_valid(event.metadata_json) THEN 1
        ELSE EXISTS (
            SELECT 1 FROM json_each(event.metadata_json) AS member
            WHERE member.key = 'manual_authorization' AND member.type = 'object'
        )
      END
    ORDER BY event.id
"""


# Read Page Feature corroboration and candidate events in the same SQLite
# snapshot. json_each retains duplicate and escaped members. Ordinary receipts
# with literal keys and digests can be screened by a substring first. The
# verifier still matches the actor, digest pair, generation and original rows.
_NUMERIC_CANDIDATES = f"""
    WITH page_grants AS MATERIALIZED (
        SELECT actor_user_id, metadata_json FROM auth_audit_log
        WHERE campaign_slug = :campaign AND character_slug = :character
          AND event_type = 'character_page_feature_grant_confirmed'
    ), grant_reviews AS MATERIALIZED (
        SELECT grant.actor_user_id, member.value AS review_digest
        FROM page_grants AS grant
        JOIN json_each(CASE WHEN {_filterable_text('grant')} AND json_valid(grant.metadata_json)
            THEN grant.metadata_json ELSE '{{}}' END) AS member
        WHERE member.key = 'review_digest' AND member.type = 'text'
          AND length(member.value) = 64 AND member.value NOT GLOB '*[^0-9a-f]*'
    ), legacy_grant_actors AS MATERIALIZED (
        SELECT DISTINCT grant.actor_user_id FROM page_grants AS grant
        WHERE NOT ({_filterable_text('grant')} AND json_valid(grant.metadata_json))
    )
    SELECT event.id, event.actor_user_id, event.event_type, event.metadata_json
    FROM auth_audit_log AS event
    WHERE event.campaign_slug = :campaign AND event.character_slug = :character
      AND event.event_type IN (
        'character_update_applied', 'character_page_feature_grant_confirmed',
        'character_native_created', 'character_native_leveled',
        'character_native_spell_selected', 'character_native_edited'
      )
      AND (event.event_type <> 'character_update_applied' OR CASE
        WHEN NOT ({_filterable_text('event')}) THEN 1
        WHEN EXISTS (
            SELECT 1 FROM legacy_grant_actors WHERE actor_user_id = event.actor_user_id
        ) THEN 1
        WHEN instr(event.metadata_json, '"numeric_actor_id"') > 0
             OR instr(event.metadata_json, char(92) || 'u') > 0 THEN CASE
            WHEN NOT json_valid(event.metadata_json) THEN 1
            ELSE EXISTS (
                SELECT 1 FROM json_each(event.metadata_json) AS member
                WHERE (member.key = 'numeric_actor_id' AND member.type = 'integer'
                       AND member.atom = event.actor_user_id)
                   OR (member.key = 'review_digest' AND member.type = 'text' AND EXISTS (
                        SELECT 1 FROM grant_reviews
                        WHERE actor_user_id = event.actor_user_id AND review_digest = member.value
                   ))
            ) END
        ELSE EXISTS (
            SELECT 1 FROM grant_reviews
            WHERE actor_user_id = event.actor_user_id
              AND instr(event.metadata_json, review_digest) > 0
        )
      END)
    ORDER BY event.id
"""


def manual_audit_candidates(connection, campaign: str, character: str):
    return connection.execute(_MANUAL_CANDIDATES, (campaign, character)).fetchall()


def numeric_audit_candidates(connection, campaign: str, character: str):
    return connection.execute(_NUMERIC_CANDIDATES, {
        "campaign": campaign, "character": character,
    }).fetchall()

