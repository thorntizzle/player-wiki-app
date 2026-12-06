from __future__ import annotations

from dataclasses import dataclass

DEFAULT_THEME_KEY = "parchment"


@dataclass(frozen=True, slots=True)
class ThemePreset:
    key: str
    label: str
    description: str
    preview_colors: tuple[str, str, str]
    css_variables: tuple[tuple[str, str], ...]
    loading_media_opacity: str


def _theme_preset(
    *,
    key: str,
    label: str,
    description: str,
    preview_surface: str,
    css_variables: dict[str, str],
    preview_accent: str | None = None,
    loading_media_opacity: str = "0.16",
) -> ThemePreset:
    return ThemePreset(
        key=key,
        label=label,
        description=description,
        preview_colors=(
            css_variables["--bg-top"],
            preview_surface,
            preview_accent or css_variables["--accent"],
        ),
        css_variables=tuple(css_variables.items()),
        loading_media_opacity=loading_media_opacity,
    )


THEME_PRESETS = (
    _theme_preset(
        key="parchment",
        label="Parchment",
        description="Warm parchment, copper accents, and the current default look.",
        preview_surface="#fff9ef",
        css_variables={
            "--bg-top": "#efe2c5",
            "--bg-bottom": "#d2b890",
            "--bg-glow": "rgba(255, 255, 255, 0.5)",
            "--bg-accent-glow": "rgba(140, 79, 49, 0.18)",
            "--surface": "rgba(255, 249, 239, 0.88)",
            "--dialog-surface": "#fff9ef",
            "--surface-strong": "rgba(255, 249, 239, 0.96)",
            "--surface-raised": "rgba(255, 252, 246, 0.82)",
            "--surface-soft": "rgba(255, 252, 246, 0.72)",
            "--surface-soft-strong": "rgba(255, 252, 246, 0.9)",
            "--surface-soft-muted": "rgba(255, 252, 246, 0.56)",
            "--surface-highlight": "rgba(247, 234, 210, 0.96)",
            "--surface-accent-soft": "rgba(245, 234, 214, 0.76)",
            "--surface-accent-strong": "rgba(248, 239, 224, 0.84)",
            "--section-bg": "linear-gradient(180deg, rgba(239, 225, 202, 0.97), rgba(220, 198, 165, 0.95))",
            "--section-bg-open": "linear-gradient(180deg, rgba(244, 232, 212, 0.98), rgba(226, 205, 174, 0.95))",
            "--session-bar-bg": "linear-gradient(180deg, rgba(255, 248, 236, 0.98), rgba(247, 234, 210, 0.95))",
            "--featured-bg": "linear-gradient(180deg, rgba(255, 251, 244, 0.98), rgba(248, 238, 220, 0.96))",
            "--input-bg": "rgba(255, 252, 246, 0.92)",
            "--overlay-accent": "rgba(140, 79, 49, 0.12)",
            "--ink": "#2f241a",
            "--muted": "#6d5b48",
            "--accent": "#8c4f31",
            "--accent-deep": "#5e2e18",
            "--border": "rgba(92, 55, 33, 0.16)",
            "--border-soft": "rgba(92, 55, 33, 0.08)",
            "--border-strong": "rgba(92, 55, 33, 0.24)",
            "--border-accent": "rgba(140, 79, 49, 0.28)",
            "--focus-ring": "rgba(94, 46, 24, 0.45)",
            "--success-border": "rgba(73, 118, 81, 0.28)",
            "--success-bg": "rgba(235, 248, 236, 0.92)",
            "--error-border": "rgba(149, 93, 84, 0.28)",
            "--error-bg": "rgba(254, 240, 237, 0.92)",
            "--danger": "#955d54",
            "--code-inline-bg": "rgba(92, 55, 33, 0.08)",
            "--code-block-bg": "#2d2118",
            "--code-block-ink": "#fff4e7",
            "--button-ink": "#fffaf4",
            "--shadow": "0 18px 48px rgba(67, 39, 22, 0.16)",
            "--shadow-strong": "0 22px 56px rgba(67, 39, 22, 0.2)",
            "--shadow-soft": "0 10px 28px rgba(67, 39, 22, 0.12)",
        },
    ),
    _theme_preset(
        key="moonlit",
        label="Moonlit Ledger",
        description="A dark brass-and-slate palette for late-night reading.",
        preview_surface="#243547",
        preview_accent="#d4b16f",
        loading_media_opacity="0.18",
        css_variables={
            "--bg-top": "#172331",
            "--bg-bottom": "#0b1118",
            "--bg-glow": "rgba(167, 199, 255, 0.12)",
            "--bg-accent-glow": "rgba(212, 177, 111, 0.18)",
            "--surface": "rgba(21, 29, 42, 0.86)",
            "--dialog-surface": "#151d2a",
            "--surface-strong": "rgba(26, 36, 51, 0.96)",
            "--surface-raised": "rgba(34, 46, 62, 0.9)",
            "--surface-soft": "rgba(28, 39, 54, 0.78)",
            "--surface-soft-strong": "rgba(31, 43, 60, 0.92)",
            "--surface-soft-muted": "rgba(26, 37, 52, 0.64)",
            "--surface-highlight": "rgba(56, 70, 89, 0.94)",
            "--surface-accent-soft": "rgba(73, 61, 34, 0.52)",
            "--surface-accent-strong": "rgba(65, 54, 34, 0.72)",
            "--section-bg": "linear-gradient(180deg, rgba(31, 44, 60, 0.98), rgba(23, 31, 43, 0.96))",
            "--section-bg-open": "linear-gradient(180deg, rgba(38, 53, 72, 0.98), rgba(25, 34, 47, 0.96))",
            "--session-bar-bg": "linear-gradient(180deg, rgba(35, 48, 66, 0.98), rgba(24, 33, 46, 0.95))",
            "--featured-bg": "linear-gradient(180deg, rgba(36, 49, 69, 0.98), rgba(28, 38, 54, 0.96))",
            "--input-bg": "rgba(24, 34, 48, 0.92)",
            "--overlay-accent": "rgba(212, 177, 111, 0.18)",
            "--ink": "#eaf1ff",
            "--muted": "#9fb0c8",
            "--accent": "#ad8040",
            "--accent-deep": "#e7c78a",
            "--border": "rgba(190, 207, 232, 0.18)",
            "--border-soft": "rgba(190, 207, 232, 0.1)",
            "--border-strong": "rgba(190, 207, 232, 0.28)",
            "--border-accent": "rgba(231, 199, 138, 0.32)",
            "--focus-ring": "rgba(231, 199, 138, 0.5)",
            "--success-border": "rgba(94, 173, 121, 0.3)",
            "--success-bg": "rgba(29, 61, 47, 0.84)",
            "--error-border": "rgba(212, 124, 112, 0.34)",
            "--error-bg": "rgba(88, 36, 36, 0.82)",
            "--danger": "#ffb0a3",
            "--code-inline-bg": "rgba(190, 207, 232, 0.12)",
            "--code-block-bg": "#0b1018",
            "--code-block-ink": "#eaf1ff",
            "--button-ink": "#10161d",
            "--shadow": "0 18px 48px rgba(1, 4, 10, 0.42)",
            "--shadow-strong": "0 22px 56px rgba(1, 4, 10, 0.52)",
            "--shadow-soft": "0 10px 28px rgba(1, 4, 10, 0.32)",
        },
    ),
    _theme_preset(
        key="verdant",
        label="Verdant Archive",
        description="Soft greens and mossy neutrals with a brighter page surface.",
        preview_surface="#fbfdf9",
        css_variables={
            "--bg-top": "#dfe9db",
            "--bg-bottom": "#9eb79f",
            "--bg-glow": "rgba(255, 255, 255, 0.42)",
            "--bg-accent-glow": "rgba(74, 126, 96, 0.18)",
            "--surface": "rgba(247, 250, 244, 0.88)",
            "--dialog-surface": "#f7faf4",
            "--surface-strong": "rgba(251, 253, 249, 0.96)",
            "--surface-raised": "rgba(251, 254, 249, 0.86)",
            "--surface-soft": "rgba(249, 252, 247, 0.72)",
            "--surface-soft-strong": "rgba(251, 254, 249, 0.9)",
            "--surface-soft-muted": "rgba(241, 247, 238, 0.62)",
            "--surface-highlight": "rgba(231, 240, 228, 0.96)",
            "--surface-accent-soft": "rgba(223, 238, 226, 0.76)",
            "--surface-accent-strong": "rgba(219, 234, 221, 0.84)",
            "--section-bg": "linear-gradient(180deg, rgba(227, 239, 228, 0.97), rgba(203, 224, 206, 0.95))",
            "--section-bg-open": "linear-gradient(180deg, rgba(236, 245, 236, 0.98), rgba(211, 230, 213, 0.95))",
            "--session-bar-bg": "linear-gradient(180deg, rgba(243, 249, 241, 0.98), rgba(226, 239, 227, 0.95))",
            "--featured-bg": "linear-gradient(180deg, rgba(252, 254, 250, 0.98), rgba(236, 245, 236, 0.96))",
            "--input-bg": "rgba(251, 254, 249, 0.92)",
            "--overlay-accent": "rgba(74, 126, 96, 0.14)",
            "--ink": "#233126",
            "--muted": "#5d7060",
            "--accent": "#4a7e60",
            "--accent-deep": "#2f583f",
            "--border": "rgba(52, 88, 63, 0.16)",
            "--border-soft": "rgba(52, 88, 63, 0.08)",
            "--border-strong": "rgba(52, 88, 63, 0.24)",
            "--border-accent": "rgba(74, 126, 96, 0.3)",
            "--focus-ring": "rgba(47, 88, 63, 0.42)",
            "--success-border": "rgba(78, 128, 82, 0.28)",
            "--success-bg": "rgba(232, 246, 234, 0.92)",
            "--error-border": "rgba(161, 94, 86, 0.28)",
            "--error-bg": "rgba(251, 239, 236, 0.92)",
            "--danger": "#a1584d",
            "--code-inline-bg": "rgba(52, 88, 63, 0.08)",
            "--code-block-bg": "#1d2b22",
            "--code-block-ink": "#f6fff8",
            "--button-ink": "#f7fff8",
            "--shadow": "0 18px 48px rgba(32, 58, 38, 0.16)",
            "--shadow-strong": "0 22px 56px rgba(32, 58, 38, 0.22)",
            "--shadow-soft": "0 10px 28px rgba(32, 58, 38, 0.12)",
        },
    ),
    _theme_preset(
        key="ember",
        label="Ember Court",
        description="Copper dusk tones with warmer highlights and bolder contrast.",
        preview_surface="#fff7f3",
        loading_media_opacity="0.14",
        css_variables={
            "--bg-top": "#f0d3bc",
            "--bg-bottom": "#a16251",
            "--bg-glow": "rgba(255, 246, 236, 0.35)",
            "--bg-accent-glow": "rgba(131, 57, 34, 0.2)",
            "--surface": "rgba(255, 245, 240, 0.88)",
            "--dialog-surface": "#fff5f0",
            "--surface-strong": "rgba(255, 250, 247, 0.96)",
            "--surface-raised": "rgba(255, 248, 244, 0.86)",
            "--surface-soft": "rgba(255, 248, 244, 0.72)",
            "--surface-soft-strong": "rgba(255, 248, 244, 0.9)",
            "--surface-soft-muted": "rgba(255, 240, 234, 0.62)",
            "--surface-highlight": "rgba(247, 224, 213, 0.96)",
            "--surface-accent-soft": "rgba(244, 220, 208, 0.76)",
            "--surface-accent-strong": "rgba(239, 210, 196, 0.84)",
            "--section-bg": "linear-gradient(180deg, rgba(244, 222, 212, 0.97), rgba(224, 190, 173, 0.95))",
            "--section-bg-open": "linear-gradient(180deg, rgba(250, 231, 222, 0.98), rgba(232, 201, 187, 0.95))",
            "--session-bar-bg": "linear-gradient(180deg, rgba(255, 242, 236, 0.98), rgba(246, 223, 213, 0.95))",
            "--featured-bg": "linear-gradient(180deg, rgba(255, 249, 245, 0.98), rgba(248, 229, 219, 0.96))",
            "--input-bg": "rgba(255, 248, 244, 0.92)",
            "--overlay-accent": "rgba(163, 76, 49, 0.14)",
            "--ink": "#351d18",
            "--muted": "#7b554b",
            "--accent": "#a34c31",
            "--accent-deep": "#6b2d1c",
            "--border": "rgba(105, 51, 35, 0.16)",
            "--border-soft": "rgba(105, 51, 35, 0.08)",
            "--border-strong": "rgba(105, 51, 35, 0.24)",
            "--border-accent": "rgba(163, 76, 49, 0.3)",
            "--focus-ring": "rgba(107, 45, 28, 0.42)",
            "--success-border": "rgba(83, 127, 84, 0.28)",
            "--success-bg": "rgba(234, 245, 232, 0.92)",
            "--error-border": "rgba(153, 78, 70, 0.28)",
            "--error-bg": "rgba(253, 237, 233, 0.92)",
            "--danger": "#9d4c43",
            "--code-inline-bg": "rgba(105, 51, 35, 0.08)",
            "--code-block-bg": "#2e1914",
            "--code-block-ink": "#fff1ea",
            "--button-ink": "#fff7f3",
            "--shadow": "0 18px 48px rgba(74, 36, 25, 0.18)",
            "--shadow-strong": "0 22px 56px rgba(74, 36, 25, 0.24)",
            "--shadow-soft": "0 10px 28px rgba(74, 36, 25, 0.14)",
        },
    ),
)

THEME_PRESET_BY_KEY = {preset.key: preset for preset in THEME_PRESETS}


def list_theme_presets() -> list[ThemePreset]:
    return list(THEME_PRESETS)


def is_valid_theme_key(value: str) -> bool:
    return value.strip().lower() in THEME_PRESET_BY_KEY


def normalize_theme_key(value: str | None) -> str:
    normalized = (value or "").strip().lower()
    if normalized in THEME_PRESET_BY_KEY:
        return normalized
    return DEFAULT_THEME_KEY


def get_theme_preset(value: str | None) -> ThemePreset:
    return THEME_PRESET_BY_KEY[normalize_theme_key(value)]
