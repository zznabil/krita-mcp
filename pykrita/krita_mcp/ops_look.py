"""Look presets, aura glow and meme text, for photo, video and social editors.

All add new layers and leave the artwork alone, so deleting the layer undoes
them.
"""

import math
import random
from xml.sax.saxutils import escape

from . import imaging
from .ops_publish import _families
from .compat import (
    QBuffer,
    QByteArray,
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QRadialGradient,
    QRect,
)
from .compat import QtCompat as Qt
from .ops import (
    OpError,
    _arg,
    _as_float,
    _insert_node,
    _refresh,
    _req,
    op,
    op_add_svg,
    resolve_document,
    resolve_node,
)
from .ops_art import _check_area

PREFIX = "Look: "
_SRGB = ("RGBA", "U8", "sRGB-elle-V2-srgbtrc.icc")
_PREMUL = QImage.Format_ARGB32_Premultiplied
_INDEXED = getattr(getattr(QImage, "Format", QImage), "Format_Indexed8")


def _paint(image, draw, mode=None, opacity=1.0):
    painter = QPainter(image)
    if mode is not None:
        painter.setCompositionMode(mode)
    painter.setOpacity(opacity)
    draw(painter)
    painter.end()
    return image


def _solid(width, height, color):
    image = QImage(width, height, _PREMUL)
    image.fill(color)
    return image


def _blur(image, radius):
    """Soft blur by halving and doubling, which Qt does natively and fast."""
    sizes = [(image.width(), image.height())]
    out = image
    for _ in range(max(1, int(round(math.log(max(radius, 2), 2))))):
        width, height = sizes[-1]
        if min(width, height) <= 2:
            break
        sizes.append((width // 2, height // 2))
        out = out.scaled(
            sizes[-1][0], sizes[-1][1], Qt.IgnoreAspectRatio, Qt.SmoothTransformation
        )
    for width, height in reversed(sizes[:-1]):
        out = out.scaled(width, height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return out.convertToFormat(_PREMUL)


def _gradient_map(image, stops):
    """Recolour by brightness: stops are (0..255, (r, g, b)), ascending."""
    table = []
    for level in range(256):
        for (lo, a), (hi, b) in zip(stops, stops[1:]):
            if lo <= level <= hi:
                t = (level - lo) / float(hi - lo)
                rgb = [int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3)]
                table.append(QColor(*rgb).rgb())
                break
    gray = image.convertToFormat(QImage.Format_Grayscale8)
    stride = gray.bytesPerLine()
    bits = gray.constBits()
    bits.setsize(stride * gray.height())
    data = bytes(bits)
    indexed = QImage(data, gray.width(), gray.height(), stride, _INDEXED)
    indexed.setColorTable(table)
    return indexed.convertToFormat(_PREMUL)


def _split(image, shift):
    """Chromatic aberration: red drifts left, blue drifts right."""
    width, height = image.width(), image.height()
    out = _solid(width, height, QColor(0, 0, 0))
    wide = width + 2 * shift
    for color, rect in (
        (QColor(255, 0, 0), QRect(-2 * shift, 0, wide, height)),
        (QColor(0, 255, 0), QRect(0, 0, width, height)),
        (QColor(0, 0, 255), QRect(0, 0, wide, height)),
    ):
        channel = _paint(
            image.copy(),
            lambda p: p.fillRect(0, 0, width, height, color),
            QPainter.CompositionMode_Multiply,
        )
        _paint(out, lambda p: p.drawImage(rect, channel), QPainter.CompositionMode_Plus)
    return out


def _grain(image, amount, seed):
    width, height = image.width(), image.height()
    data = random.Random(seed).randbytes(width * height)
    noise = QImage(data, width, height, width, QImage.Format_Grayscale8)
    return _paint(
        image,
        lambda p: p.drawImage(0, 0, noise),
        QPainter.CompositionMode_Overlay,
        amount,
    )


def _radial(image, stops, mode=None, opacity=1.0):
    width, height = image.width(), image.height()
    gradient = QRadialGradient(width / 2.0, height / 2.0, math.hypot(width, height) / 2)
    for position, color in stops:
        gradient.setColorAt(position, color)
    return _paint(
        image, lambda p: p.fillRect(0, 0, width, height, gradient), mode, opacity
    )


def _vignette(image, alpha):
    clear, dark = QColor(0, 0, 0, 0), QColor(0, 0, 0, alpha)
    return _radial(image, ((0.0, clear), (0.55, clear), (1.0, dark)))


def _tint(image, color, mode, opacity):
    rect = image.rect()
    return _paint(image, lambda p: p.fillRect(rect, color), mode, opacity)


def _bloom(image, radius, opacity):
    soft = _blur(image, radius)
    return _paint(
        image,
        lambda p: p.drawImage(0, 0, soft),
        QPainter.CompositionMode_Screen,
        opacity,
    )


def _phonk(flat, unit, seed):
    stops = (
        (0, (6, 0, 14)),
        (80, (46, 8, 84)),
        (160, (190, 16, 66)),
        (235, (255, 120, 160)),
        (255, (255, 235, 245)),
    )
    out = _split(_gradient_map(flat, stops), max(2, int(unit * 0.008)))
    return _vignette(_grain(out, 0.22, seed), 200)


def _aura(flat, unit, seed):
    out = _bloom(flat.copy(), unit * 0.05, 0.65)
    _radial(
        out,
        (
            (0.0, QColor(255, 120, 220)),
            (0.55, QColor(130, 60, 255)),
            (1.0, QColor(0, 200, 255)),
        ),
        QPainter.CompositionMode_SoftLight,
    )
    return _vignette(out, 130)


def _vhs(flat, unit, seed):
    out = _split(_blur(flat, 2), max(2, int(unit * 0.01)))
    _tint(out, QColor(46, 26, 66), QPainter.CompositionMode_Screen, 0.7)
    step = max(3, int(unit / 270))
    width, height = out.width(), out.height()

    def scanlines(painter):
        for y in range(0, height, step):
            painter.fillRect(0, y, width, max(1, step // 2), QColor(0, 0, 0, 70))

    return _grain(_paint(out, scanlines), 0.18, seed)


def _cinematic(flat, unit, seed):
    stops = (
        (0, (5, 18, 28)),
        (90, (24, 92, 110)),
        (170, (220, 134, 70)),
        (255, (255, 238, 214)),
    )
    grade = _gradient_map(flat, stops)
    out = _paint(flat.copy(), lambda p: p.drawImage(0, 0, grade), opacity=0.5)
    return _vignette(out, 150)


def _noir(flat, unit, seed):
    stops = (
        (0, (0, 0, 0)),
        (60, (16, 16, 16)),
        (128, (122, 122, 122)),
        (200, (232, 232, 232)),
        (255, (255, 255, 255)),
    )
    return _vignette(_grain(_gradient_map(flat, stops), 0.2, seed), 190)


def _dreamy(flat, unit, seed):
    out = _bloom(flat.copy(), unit * 0.03, 0.75)
    return _tint(out, QColor(255, 196, 228), QPainter.CompositionMode_SoftLight, 0.7)


def _deepfry(flat, unit, seed):
    out = flat.copy()
    for _ in range(2):
        _paint(
            out,
            lambda p: p.drawImage(0, 0, flat),
            QPainter.CompositionMode_Overlay,
        )
    _grain(out, 0.35, seed)
    # A very low quality JPEG round trip gives the real crunchy artefacts.
    packed = QByteArray()
    buffer = QBuffer(packed)
    buffer.open(QBuffer.WriteOnly)
    out.convertToFormat(QImage.Format_RGB32).save(buffer, "JPEG", 8)
    buffer.close()
    fried = QImage()
    if not fried.loadFromData(packed, "JPEG"):
        raise OpError("This Krita build cannot encode JPEG.")
    return fried.convertToFormat(_PREMUL)


LOOKS = {
    "aura": _aura,
    "cinematic": _cinematic,
    "deepfry": _deepfry,
    "dreamy": _dreamy,
    "noir": _noir,
    "phonk": _phonk,
    "vhs": _vhs,
}


def _new_layer(doc, parent, ui_index, name, rect, image):
    """A paint layer holding `image` at `rect`, in the document's colour space."""
    node = doc.createNode(name, "paintlayer")
    _insert_node(parent, node, ui_index)
    try:
        # `image` holds sRGB values, so a linear RGBA/U8 layer converts too.
        convert = (node.colorModel(), node.colorDepth(), node.colorProfile()) != _SRGB
        if convert:
            node.setColorSpace(*_SRGB)
            doc.waitForDone()
        imaging.write_node_image(
            node, rect, image.convertToFormat(QImage.Format_ARGB32)
        )
        if convert:
            node.setColorSpace(doc.colorModel(), doc.colorDepth(), doc.colorProfile())
    except Exception:
        node.remove()
        raise
    return node


def _free_name(doc, wanted):
    taken = {node.name() for node in doc.rootNode().findChildNodes("", True)}
    name, n = wanted, 2
    while name in taken:
        name, n = "{0} {1}".format(wanted, n), n + 1
    return name


@op("apply_look", timeout=600.0, mutates=True)
def op_apply_look(params):
    doc = resolve_document(params.get("document"))
    look = str(_req(params, "look")).lower()
    if look not in LOOKS:
        raise OpError(
            "Unknown look {0!r}. Looks: {1}.".format(look, ", ".join(sorted(LOOKS)))
        )
    strength = _as_float(_arg(params, "strength", 1.0), "strength")
    if not 0.0 < strength <= 1.0:
        raise OpError("strength must be above 0 and at most 1")
    seed = int(_as_float(_arg(params, "seed", 0), "seed"))
    width, height = doc.width(), doc.height()
    _check_area(width, height)

    # An earlier look must not be graded again: looks replace each other.
    hidden = [
        node
        for node in doc.topLevelNodes()
        if node.name().startswith(PREFIX) and node.visible()
    ]
    for node in hidden:
        node.setVisible(False)
    try:
        _refresh(doc)
        source = doc.projection(0, 0, width, height)
        if source.isNull():
            raise OpError("Krita returned an empty image.")
        # Opaque, with straight colour: inherit-alpha clips the result to the
        # art, so soft edges and transparent parts keep their own alpha.
        flat = source.convertToFormat(QImage.Format_RGB32).convertToFormat(_PREMUL)
        out = LOOKS[look](flat, min(width, height), seed)
        name = _free_name(doc, PREFIX + look)
        node = _new_layer(doc, doc.rootNode(), 0, name, QRect(0, 0, width, height), out)
        node.setInheritAlpha(True)
    except Exception:
        for node in hidden:
            node.setVisible(True)
        _refresh(doc)
        raise
    node.setOpacity(int(round(strength * 255)))
    doc.setModified(True)
    _refresh(doc)
    return {"layer": name, "hidden": [node.name() for node in hidden]}


def _fit_lines(text, family, size, width, max_lines):
    """Largest size <= `size` at which `text` wraps into `max_lines` lines."""
    words = text.split()
    while True:
        font = QFont(family)
        font.setPixelSize(int(size))
        metrics = QFontMetricsF(font)
        lines = []
        for word in words:
            joined = lines[-1] + " " + word if lines else word
            if lines and metrics.horizontalAdvance(joined) <= width:
                lines[-1] = joined
            else:
                lines.append(word)
        fits = len(lines) <= max_lines and all(
            metrics.horizontalAdvance(line) <= width for line in lines
        )
        if fits or size <= 8:
            return lines, int(size)
        size *= 0.9


def _text_svg(lines, size, centre, first_baseline, family, outlined):
    """One <text> per line; outlined text is a black stroke under white fill."""
    styles = (
        (
            'fill="#000000" stroke="#000000" stroke-width="{0:.1f}" '
            'stroke-linejoin="round"'.format(size / 7.0),
            'fill="#ffffff"',
        )
        if outlined
        else ('fill="#000000"',)
    )
    out = []
    for style in styles:
        for number, line in enumerate(lines):
            out.append(
                '<text x="{0:.1f}" y="{1:.1f}" text-anchor="middle" '
                'font-family="{2}" font-size="{3}" {4}>{5}</text>'.format(
                    centre,
                    first_baseline + number * size * 1.15,
                    family,
                    size,
                    style,
                    escape(line),
                )
            )
    return "".join(out)


_BAR = "krita_mcp/meme-bar"


@op("make_meme", timeout=180.0, mutates=True)
def op_make_meme(params):
    doc = resolve_document(params.get("document"))
    top, bottom, caption = (
        " ".join(str(params.get(key) or "").split())
        for key in ("top", "bottom", "caption")
    )
    if not (top or bottom or caption):
        raise OpError("Give at least one of top, bottom or caption.")
    if max(len(top), len(bottom), len(caption)) > 300:
        raise OpError("Meme text is at most 300 characters per line of text.")
    family = str(_arg(params, "font", "Impact"))
    if any(c in family for c in "\"'<>&"):
        raise OpError("font is not a valid family name.")
    if family != "Impact" and family.lower() not in {f.lower() for f in _families()}:
        raise OpError("No font {0!r} is installed; see list_fonts.".format(family),
                      kind="not_found")
    width, height = doc.width(), doc.height()
    # Calling again replaces the earlier meme text and its caption bar.
    old = [n for n in doc.topLevelNodes()
           if n.name().startswith("Meme text") and n.visible()]
    previous = bytes(doc.annotation(_BAR)).decode().split()
    if old:
        for node in old:
            node.setVisible(False)
        # Crop the old bar only if the canvas is still as that call left it.
        if len(previous) == 3 and previous[1:] == [str(width), str(height)]:
            height -= int(previous[0])
            doc.resizeImage(0, int(previous[0]), width, height)
            doc.waitForDone()
    if previous:
        doc.removeAnnotation(_BAR)
    unit = min(width, height)
    room = width * 0.94

    bar = 0
    parts = []
    if caption:
        lines, size = _fit_lines(caption, "Arial", unit * 0.075, room, 4)
        bar = int(size * 1.15 * len(lines) + size * 0.8)
        _check_area(width, height + bar)
        # The canvas grows upwards, so the picture stays where it is under it.
        doc.resizeImage(0, -bar, width, height + bar)
        doc.setAnnotation(_BAR, "meme caption bar", QByteArray(
            "{0} {1} {2}".format(bar, width, height + bar).encode()))
        doc.waitForDone()
        height += bar
        parts.append(
            '<rect x="0" y="0" width="{0}" height="{1}" fill="#ffffff"/>'.format(
                width, bar
            )
        )
        parts.append(_text_svg(lines, size, width / 2.0, size * 1.25, "Arial", False))
    if top:
        lines, size = _fit_lines(top.upper(), family, unit * 0.13, room, 3)
        parts.append(
            _text_svg(lines, size, width / 2.0, bar + size * 1.05, family, True)
        )
    if bottom:
        lines, size = _fit_lines(bottom.upper(), family, unit * 0.13, room, 3)
        first = height - size * 0.3 - (len(lines) - 1) * size * 1.15
        parts.append(_text_svg(lines, size, width / 2.0, first, family, True))

    name = _free_name(doc, "Meme text")
    op_add_svg(
        {
            "document": params.get("document"),
            "layer": name,
            "svg": '<svg xmlns="http://www.w3.org/2000/svg" width="{0}" '
            'height="{1}">{2}</svg>'.format(width, height, "".join(parts)),
        }
    )
    result = {"layer": name, "width": width, "height": height, "caption_bar": bar}
    if old:
        result["hidden"] = [n.name() for n in old]
    return result


@op("add_glow", timeout=600.0, mutates=True)
def op_add_glow(params):
    doc = resolve_document(params.get("document"))
    node = resolve_node(doc, _req(params, "layer"))
    color = imaging.parse_color(_arg(params, "color", "#a855f7"))
    size = _as_float(_arg(params, "size", 40), "size")
    if not 1 <= size <= 500:
        raise OpError("size must be between 1 and 500 pixels")
    passes = int(_as_float(_arg(params, "intensity", 2), "intensity"))
    if not 1 <= passes <= 5:
        raise OpError("intensity must be between 1 and 5")
    imaging.require_pixel_ops(node)
    _refresh(doc)
    pad = int(size * 2)
    rect = node.bounds().adjusted(-pad, -pad, pad, pad)
    rect = rect.intersected(QRect(0, 0, doc.width(), doc.height()))
    if node.bounds().isEmpty() or rect.isEmpty():
        raise OpError(
            "Layer {0!r} has nothing on the canvas to glow.".format(node.name())
        )
    width, height = rect.width(), rect.height()
    _check_area(width, height)
    data = bytes(node.projectionPixelData(rect.x(), rect.y(), width, height))
    art = QImage(data, width, height, width * 4, QImage.Format_ARGB32).copy()

    shape = _paint(
        _solid(width, height, QColor(color.red(), color.green(), color.blue())),
        lambda p: p.drawImage(0, 0, art),
        QPainter.CompositionMode_DestinationIn,
    )
    grown = _solid(width, height, QColor(0, 0, 0, 0))

    def spread(painter):
        painter.drawImage(0, 0, shape)
        for step in range(16):
            angle = math.pi * step / 8
            painter.drawImage(
                int(round(math.cos(angle) * size * 0.4)),
                int(round(math.sin(angle) * size * 0.4)),
                shape,
            )

    soft = _blur(_paint(grown, spread), size * 0.6)

    def stack(painter):
        for _ in range(passes):
            painter.drawImage(0, 0, soft)

    glow = _paint(_solid(width, height, QColor(0, 0, 0, 0)), stack)

    parent = node.parentNode()
    ids = [sibling.uniqueId() for sibling in parent.childNodes()]
    name = _free_name(doc, "Glow: " + node.name())
    _new_layer(doc, parent, len(ids) - ids.index(node.uniqueId()), name, rect, glow)
    doc.setModified(True)
    _refresh(doc)
    return {"layer": name, "below": node.name()}
