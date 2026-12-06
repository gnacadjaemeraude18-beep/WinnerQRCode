"""Logos et photos de plats : on ne garde jamais le fichier envoyé tel quel.
L'image est relue, vérifiée, redimensionnée puis ré-encodée : ça supprime les métadonnées
(position GPS, etc.), neutralise les fichiers piégés et limite le poids."""
import colorsys
import io

from PIL import Image, ImageDraw, ImageOps, UnidentifiedImageError

Image.MAX_IMAGE_PIXELS = 30_000_000  # protège contre les images « bombes » (immenses une fois décompressées)
MAX_UPLOAD = 5_000_000
ALLOWED = {"JPEG", "PNG", "WEBP"}      # pas de SVG : un SVG peut contenir du code


class BadImage(ValueError):
    pass


def _open(data: bytes) -> Image.Image:
    if not data:
        raise BadImage("Aucune image reçue")
    if len(data) > MAX_UPLOAD:
        raise BadImage("Image trop lourde (5 Mo maximum)")
    try:
        im = Image.open(io.BytesIO(data))
        fmt = im.format
        im.load()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise BadImage("Image non reconnue : utilisez un fichier PNG, JPEG ou WebP")
    if fmt not in ALLOWED:
        raise BadImage("Format refusé : utilisez un fichier PNG, JPEG ou WebP")
    return ImageOps.exif_transpose(im)


LOGO_SHARE = 0.19   # largeur du logo, en part de celle du QR code : ~4 % de la surface, très en deçà de ce que la correction d'erreur absorbe


def qr_png(url: str, logo: bytes | None = None) -> bytes:
    """QR code en PNG. Avec un logo : correction d'erreur maximale (niveau H : jusqu'à ~30 % du code peut être illisible
    sans empêcher la lecture) et un logo discret, sur une pastille blanche, au centre. Sans logo, ou si le logo
    est illisible : un QR code classique."""
    import qrcode
    from qrcode.constants import ERROR_CORRECT_H, ERROR_CORRECT_M
    mark = None
    if logo:
        try:
            mark = _open(logo).convert("RGBA")
        except (BadImage, OSError, ValueError, Image.DecompressionBombError):   # image piégée : QR code simple
            mark = None
    qr = qrcode.QRCode(error_correction=ERROR_CORRECT_H if mark else ERROR_CORRECT_M, box_size=10, border=4)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("RGBA")
    if mark:
        side = int(img.width * LOGO_SHARE)
        mark.thumbnail((side, side))
        pad = max(6, side // 8)
        badge = Image.new("RGBA", (mark.width + 2 * pad, mark.height + 2 * pad), (0, 0, 0, 0))
        ImageDraw.Draw(badge).rounded_rectangle((0, 0, badge.width - 1, badge.height - 1), radius=pad * 2, fill="white")
        badge.alpha_composite(mark, (pad, pad))
        img.alpha_composite(badge, ((img.width - badge.width) // 2, (img.height - badge.height) // 2))
    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG")
    return out.getvalue()


def dominant_color(im: Image.Image) -> str | None:
    """La couleur vive la plus présente du logo (on ignore le blanc, le noir, les gris et le transparent)."""
    small = im.convert("RGBA")
    small.thumbnail((64, 64))
    buckets: dict[tuple, list] = {}
    pixels = small.get_flattened_data() if hasattr(small, "get_flattened_data") else small.getdata()
    for r, g, b, a in pixels:
        if a < 200:
            continue
        _, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if s < 0.3 or v < 0.2 or v > 0.97:
            continue
        acc = buckets.setdefault((r // 32, g // 32, b // 32), [0, 0, 0, 0])
        acc[0] += r; acc[1] += g; acc[2] += b; acc[3] += 1
    if not buckets:
        return None
    r, g, b, n = max(buckets.values(), key=lambda x: x[3])
    return "#%02x%02x%02x" % (round(r / n), round(g / n), round(b / n))


def clean_logo(data: bytes) -> tuple[bytes, str | None]:
    """PNG de 512 px au plus (la transparence est gardée) et la couleur dominante du logo."""
    im = _open(data).convert("RGBA")
    im.thumbnail((512, 512))
    out = io.BytesIO()
    im.save(out, "PNG", optimize=True)
    return out.getvalue(), dominant_color(im)


def clean_photo(data: bytes) -> bytes:
    """JPEG de 900 px au plus, sur fond blanc si l'image était transparente."""
    im = _open(data)
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        flat = Image.new("RGB", im.size, (255, 255, 255))
        flat.paste(im, mask=im.split()[-1])
        im = flat
    im = im.convert("RGB")
    im.thumbnail((900, 900))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=82, optimize=True)
    return out.getvalue()
