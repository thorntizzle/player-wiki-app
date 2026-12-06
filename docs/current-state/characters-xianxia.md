# Characters: Xianxia

Last updated: 2026-10-05

## Owns

- Xianxia character definition/state model, native create, manual existing-character import, read/session sheets, Cultivation, Realm Ascension, approval records, Xianxia inventory/currency, and current deferred automation boundaries.

## Current User-Facing Behavior

Xianxia sheets are read-only while mechanics are paused. Existing Campaign,
Wiki, Session, Character and Systems reads keep their access rules. Character
creation, manual import, sheet edits, deletion and Cultivation are paused in both
browser and API. Authorized account assignment remains available. Backup and
restore preserve the exact ruleset, definition, state and references.

The data and mechanics sections below describe the retained Xianxia model.

- Xianxia character detail subpages: `Quick Reference`, `Martial Arts`, `Techniques`, `Resources`, `Skills`, `Equipment`, `Inventory`, `Portrait`, `Personal`, `Notes`, and `Controls`.
- Xianxia omits DND-5E Spellcasting and Features routes. The shared Play
  Character panel uses the archived Xianxia read sections for Xianxia and
  selects the dedicated DND-5E workspace for DND-5E sheets.
- Play Character uses the archived Xianxia read sections and labels. The
  Portrait tab displays that Character's image or a no-portrait state. The
  same read-only notice appears beside the sheet name in Play and Character.
  The roster points readers to existing sheets. The standalone Controls subpage
  labels its available action **Account assignment** for authorized app admins.
- The Character roster and sheet display the saved Xianxia Realm for blank
  labels and exact stock labels such as `Mortal Xianxia Character`. Custom
  labels keep their saved text. The same display rule applies in Play and
  uses the top-level Xianxia data without changing the saved profile or state.
- The standalone sheet and Play Character show the same read-only Quick Reference cards. These include Defense, Realm action count, Effort damage, check formula, EASY/Normal/HARD reminders, Honor reminders, Skills guardrails, Stance Break when relevant, active Stance/Aura reminders, and linked rule-text references.
- Xianxia Quick Reference rule reminders are projected from structured Systems `xianxia_rule_facets` such as `guardrails`, `break_reference`, `active_state_reminders`, and `quick_reference`; the presenter does not keyword-scan rule prose for those cards.
- Basic Action details and Systems-backed Quick Reference text, titles and links use the current viewer's Systems entry access in standalone Character, Play and the Character API. Saved Character observations and local derivations, including current Honor and zero Stance, remain readable when a Systems entry is unavailable.
- Martial Arts shows linked arts, rank-progress ladders, learned rank-granted abilities, Systems links, and intentional incomplete-draft markers.
- Player Martial Art and Generic Technique presentation shows linked Systems text, rank metadata, and Systems hrefs only when the claimed entry belongs to the selected active library and exact active source row, its campaign source is enabled, and it is visible to the current viewer. Stored Character names and notes remain available when a linked entry is inaccessible.
- Techniques shows known Generic Techniques, Basic Actions, approval history,
  and any prepared Dao Immolating notes. The standalone sheet and Play render
  Basic Action details on Techniques. Play keeps the visible action count in
  navigation across panes. The full Character API includes visible Basic Action
  details.
- Resources shows current/max HP, Stance, Jing/Qi/Shen, Yin/Yang, Dao, Insight, and active Stance/Aura names.
- Full Character Resources displays the stored Dying Rounds value as
  `Not recorded` or zero to six rounds remaining. Save and Clear are paused.
- Dying Rounds never roll, decrement, reset, or infer death automatically. Zero is a recorded zero, distinct from blank; HP, healing, rests, and Session events preserve the value.
- Equipment shows necessary weapons/tools, equipped inventory, and Defense breakdown. Equipped Armor is presentation-only and does not drive Defense yet.
- Inventory supports modeled Xianxia item rows plus Coin, Supply, and Spirit Stones.
- Portrait displays the current portrait. Personal displays the stored physical
  description and background.

## Current Data Contract

- Xianxia `definition.yaml` carries `system: Xianxia` and a top-level `xianxia` stable definition block.
- Stable fields include Realm, actions per turn, Honor/Reputation, Attributes, Efforts, Energy maxima, Yin/Yang maxima, Dao max, Insight balance, durability maxima, manual armor bonus, derived Defense, trained skills, necessary weapons/tools, Martial Arts, Generic Techniques, variants, Dao Immolating records, approval requests, companions, and advancement history.
- Xianxia mutable state lives in SQLite under a top-level `xianxia` state block.
- `xianxia.dying_rounds_remaining` is nullable mutable state, defaulting to null for legacy/new characters. Its isolated Save/Clear operation uses the shared atomic revision check and preserves unrelated state and definition files. It is excluded from stable definition input.
- Mutable fields include current HP/temp HP, current Stance/temp Stance, Jing/Qi/Shen, Yin/Yang, current Dao, active Stance/Aura, Coin/Supply/Spirit Stones, modeled inventory rows, and player notes.
- Shared top-level HP/temp HP, inventory, and notes stay synchronized for existing state-store compatibility. DND currency and spell/resource state stay separate.

## Paused Create And Import Workflows

- Native Xianxia create dispatches through `player_wiki/system_policy.py` and `player_wiki/xianxia_character_builder.py`.
- Create validates six Attributes with exactly 6 total points and max 3 each, five Efforts with exactly 5 total points and max 3 each, Jing/Qi/Shen maxima with exactly 3 total points, exactly three trained skills, and a starting Martial Art package of either one Novice plus one Initiate or three Initiates.
- Starting Martial Arts come from enabled seeded shared and GM-created custom `martial_art` Systems rows. Custom-source Martial Arts are valid Initiate/Novice options even without seeded rank metadata.
- Create infers only necessary weapons/tools from Martial Art style metadata and known tool-bearing trained skills.
- Create defaults Realm to Mortal, actions to 2, Yin/Yang to 1/1, HP/Stance to 10/10, Insight to available 0/spent 0, current Dao to 0 unless explicitly granted, and Xianxia currency to 0.
- Generic Techniques default to none. Starting Generic Techniques are recorded only when a DM/GM explicitly selects enabled `generic_technique` Systems rows as GM grants.
- Manual existing-character import at `/campaigns/<slug>/characters/import/xianxia-manual` accepts loose copied values, previews before writing, writes normal Xianxia definition/state files, imports maxima rather than current/temp resource values, initializes current pools from maxima, initializes temp HP/Stance to 0, initializes current Dao to 0, and keeps Active Stance/Aura blank.

## Paused Cultivation And Advancement Workflows

The following sections describe the retained mechanics for future reactivation.

- Cultivation is Xianxia-only at `/campaigns/<slug>/characters/<characterSlug>/cultivation`.
- DM/admin users can record Insight counter adjustments, Gathering Insight downtime gains, direct Cultivation Energy spends, Meditation Yin/Yang spends, Conditioning HP/Effort spends, Training Stance/Attribute spends, Martial Art rank spends, Generic Technique purchases, approved Dao Immolating use recording, Realm Ascension review/reset/rebuild, and final GM confirmation.
- Maximum-increase spend paths update definition-level maxima while preserving current mutable pools until rest or explicit state edit changes them.
- Martial Art rank spends preserve teacher/breakthrough requirements as non-blocking notes. Legendary rank requires all prior ranks plus a quest/mythic-master note.
- Generic Technique purchases use enabled Systems rows and do not require a Master.

## Realm Ascension

- Realm Ascension review starts by verifying the current Stat-max prerequisite and recording pending GM-review details while preserving current definition/state.
- Reset clears only stable Attributes and Efforts after pending review and records a pre-ascension stable-definition snapshot. A matching reset without its later rebuild temporarily blocks Attribute and Effort spending before charge or history changes. The retained model permits HP Conditioning and Stance Training in this intermediate state.
- Mortal-to-Immortal rebuild validates 15 Attribute/Effort points, max 6 per Stat, promotes Realm to Immortal, derives action count 3, supports legal HP/Stance trades, and records pre/post snapshots.
- Immortal-to-Divine rebuild validates 25 Attribute/Effort points, max 12 per Stat, promotes Realm to Divine, derives action count 4, supports legal HP/Stance trades, and records pre/post snapshots.
- Final GM confirmation requires a note, marks the rebuild confirmed, records `realm_ascension_gm_confirmation_recorded`, and blocks another Realm review while a rebuild remains unconfirmed.

## Approval Records

- Karmic Constraint and Ascendant Art records normalize through `xianxia.variants`.
- Dao Immolating use records normalize through `xianxia.dao_immolating_techniques.use_history`.
- These approval-gated record families force approval-required state, default to Pending, canonicalize common rejected aliases, and preserve approval notes/timestamps.
- Dao Immolating use records normalize a fixed 10 Insight cost and one-use marker. Approved unused records can be recorded as spent by DM/admin users.
- Prepared Dao Immolating records are optional preparation notes and can be attached as support to a use request; they are not prerequisites.

## Known Limits

- No DND Armor Class, DND attack, or DND spellcasting behavior applies to Xianxia.
- No automated attack/damage resolution, target effects, active-state switching enforcement, companion derivation, social check automation, skill-based combat bonuses, Spirit Stone consumption automation, armor-derived Defense from inventory, Dying Rounds automation, statuses, or combat automation exists yet.
- Full Karmic/Ascendant authoring and GM approval decision/enforcement forms remain deferred.

## Related Backlog

- `.local/roadmaps/character-backlog.md`
- `.local/roadmaps/xianxia-backlog.md`
- Historical source: `.local/xianxia-implementation-roadmap.md`

## Source Pointers

- `player_wiki/system_policy.py`
- `player_wiki/xianxia_character_model.py`
- `player_wiki/xianxia_character_builder.py`
- `player_wiki/xianxia_character_importer.py`
- `player_wiki/xianxia_advancement.py`
- `player_wiki/xianxia_cultivation.py`
