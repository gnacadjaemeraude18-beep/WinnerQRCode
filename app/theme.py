"""Couleurs du restaurant : à partir d'UNE couleur, on déduit tout le thème (clair et sombre)
en garantissant un contraste lisible (WCAG, 4,5 : 1 minimum) pour les textes et les boutons."""
import colorsys
import re

DEFAULT_COLOR = "#0e8a5f"
WHITE = (255, 255, 255)
LIGHT_SURFACE = WHITE
DARK_SURFACE = (23, 33, 28)
DARK_INK = (6, 21, 13)
MIN_CONTRAST = 4.7   # le WCAG AA exige 4,5 pour du texte normal ; marge pour l'arrondi des couleurs en hexadécimal
SOFT_SHARE = {"light": 0.12, "dark": 0.22}   # part de la couleur dans le fond teinté


def normalize_color(text: str) -> str:
    """'#0E8A5F' ou '#0a5' -> '#0e8a5f'. Lève ValueError si ce n'est pas une couleur."""
    t = (text or "").strip().lower()
    if re.fullmatch(r"#[0-9a-f]{3}", t):
        t = "#" + "".join(ch * 2 for ch in t[1:])
    if not re.fullmatch(r"#[0-9a-f]{6}", t):
        raise ValueError("Couleur invalide (format attendu : #0e8a5f)")
    return t


def to_rgb(color: str) -> tuple[int, int, int]:
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def to_hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, round(v))) for v in rgb)


def luminance(rgb) -> float:
    def f(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (f(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _soft(accent, surface, share):
    return tuple(x * share + y * (1 - share) for x, y in zip(accent, surface, strict=True))


def _adjust(rgb, surface, share, direction: int, foregrounds):
    """Éclaircit (+1) ou assombrit (-1) la couleur, sans changer sa teinte, jusqu'à être lisible
    à la fois sur le fond de la page, sur le fond légèrement teinté (pastilles, bandeaux),
    et assez contrastée avec le texte d'un bouton rempli de cette couleur."""
    h, l, s = colorsys.rgb_to_hls(*(v / 255 for v in rgb))
    for _ in range(80):
        out = tuple(v * 255 for v in colorsys.hls_to_rgb(h, l, s))
        if (contrast(out, surface) >= MIN_CONTRAST and contrast(out, _soft(out, surface, share)) >= MIN_CONTRAST
                and max(contrast(out, f) for f in foregrounds) >= MIN_CONTRAST):
            return out
        l += direction * 0.01
        if not 0 <= l <= 1:
            break
    return (0, 0, 0) if direction < 0 else (255, 255, 255)


def make_theme(color: str | None) -> dict:
    """Thème complet pour l'écran du client, déduit d'une couleur."""
    base = normalize_color(color) if color else DEFAULT_COLOR
    rgb = to_rgb(base)
    light = _adjust(rgb, LIGHT_SURFACE, SOFT_SHARE["light"], -1, [WHITE])
    dark = _adjust(rgb, DARK_SURFACE, SOFT_SHARE["dark"], +1, [DARK_INK, WHITE])
    dark_fg = DARK_INK if contrast(dark, DARK_INK) >= contrast(dark, WHITE) else WHITE
    return {
        "base": base,
        "light": {"accent": to_hex(light), "accent_fg": "#ffffff",
                  "accent_soft": to_hex(_soft(light, LIGHT_SURFACE, SOFT_SHARE["light"]))},
        "dark": {"accent": to_hex(dark), "accent_fg": to_hex(dark_fg),
                 "accent_soft": to_hex(_soft(dark, DARK_SURFACE, SOFT_SHARE["dark"]))},
    }
