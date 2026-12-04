"""Exact stock providers shared by prepared Inventory and Equipment paths.

Each consumer selects its own groups and checks them with its own admission
policy. App-local aliases, visibility, and boundary recipes stay with their
consumers.
"""

from ._native_read_policy import _capture_function_recipe
from . import campaign_item_mechanics
from . import character_equipment_activation
from . import character_item_capabilities
from . import character_item_casting
from . import character_item_prepared
from . import character_item_receipts
from . import character_item_storage
from . import character_mechanics_projection
from . import prepared_character_store
from . import system_policy


def _recipes(owner, names):
    return tuple(
        (owner, name, _capture_function_recipe(vars(owner).get(name)))
        for name in names
    )


INVENTORY_DISPLAY_RECIPES = (
    _recipes(character_item_casting, ("context", "bind_context", "slot_options",
        "_current_spell_reference", "_spell_reference"))
    + _recipes(character_item_storage, (
        "present_storage", "present_store_choices", "compatible_storage_choices", "_storage_slot_options",
        "qualified_ledger", "witnessed_ledger", "_valid_ledger_shape",
        "_matches_current_spells", "_valid_metrics", "load_checkpoints", "slot_value_digest",
        "_decode_receipt", "_ordinary_cast_receipt", "_receipt_checkpoint",
        "_unique_receipt_fields", "_reject_receipt_constant", "_finite_receipt_float", "checkpoint_rows",
    ))
    + _recipes(character_item_prepared, ("slot_value_digest", "_decode_receipt", "_receipt_checkpoint",
        "checkpoint_rows"))
    + _recipes(character_item_receipts, ("checkpoint_rows",))
    + _recipes(character_item_capabilities, (
        "item_action_audit_rows", "item_action_receipt_identity", "item_checkpoint_matches", "_text",
    ))
    + _recipes(character_equipment_activation, ("effective_inventory_rows", "activation_marker_kind"))
)

ITEM_METADATA_RECIPES = (
    _recipes(character_mechanics_projection, ("resolve_projected_item_metadata", "normalize_page_ref_slug"))
    + _recipes(campaign_item_mechanics, (
        "campaign_item_mechanics_is_approved", "is_campaign_item_mechanics_metadata",
        "campaign_item_character_metadata",
    ))
)

SYSTEM_POLICY_RECIPES = _recipes(system_policy, (
    "_normalize_system_key", "normalize_system_code", "system_policy_for_code", "is_xianxia_system",
))

SIGNED_SECTION_RECIPES = _recipes(prepared_character_store, ("verify_section", "current_token"))
