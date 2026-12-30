"""Rewrite SVG so Krita's importer keeps what a browser would show.

Krita drops `<use>` references and ignores font settings inherited from the
root or a group, so both are made explicit before Krita sees the file. A root
with a viewBox but no size also gets one, so one SVG unit is one canvas pixel.
"""

import copy
import xml.etree.ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
_XLINK_HREF = "{%s}href" % XLINK_NS

_INHERITED = (
    "font-family",
    "font-size",
    "font-weight",
    "font-style",
    "text-anchor",
    "fill",
)
# Referenced by url(#id), so their ids must survive cloning.
_PAINT_SERVERS = (
    "linearGradient",
    "radialGradient",
    "pattern",
    "clipPath",
    "mask",
    "marker",
    "filter",
)
# Attributes that size or name a <symbol> rather than paint its content.
_SYMBOL_GEOMETRY = (
    "id",
    "viewBox",
    "width",
    "height",
    "x",
    "y",
    "preserveAspectRatio",
    "overflow",
    "refX",
    "refY",
)

ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)


def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _number(text, default=0.0):
    try:
        return float(str(text).strip().rstrip("px"))
    except ValueError:
        return default


def _viewbox(element):
    parts = (element.get("viewBox") or "").replace(",", " ").split()
    if len(parts) != 4:
        return None
    try:
        box = [float(p) for p in parts]
    except ValueError:
        return None
    return box if box[2] > 0 and box[3] > 0 else None


def _style(element):
    out = {}
    for declaration in (element.get("style") or "").split(";"):
        name, sep, value = declaration.partition(":")
        if sep:
            out[name.strip()] = value.strip()
    return out


def _fit_transform(symbol, use):
    """The transform a viewBox-ed <symbol> gets when a <use> sizes it."""
    box = _viewbox(symbol)
    if box is None:
        return ""
    min_x, min_y, width, height = box
    out_w = _number(use.get("width") or symbol.get("width") or width, width)
    out_h = _number(use.get("height") or symbol.get("height") or height, height)
    sx, sy = out_w / width, out_h / height
    if (symbol.get("preserveAspectRatio") or "").strip() != "none":
        sx = sy = min(sx, sy)  # the default: xMidYMid meet
    tx = (out_w - width * sx) / 2 - min_x * sx
    ty = (out_h - height * sy) / 2 - min_y * sy
    return "translate({0:g},{1:g}) scale({2:g},{3:g})".format(tx, ty, sx, sy)


class _Rewriter(object):
    def __init__(self, root):
        self.ns = root.tag[:-3]  # "{namespace}" or ""
        self.ids = {e.get("id"): e for e in root.iter() if e.get("id")}
        self.changed = False

    def inline(self, parent, seen):
        for index, child in enumerate(list(parent)):
            name = _local(child.tag)
            if name == "symbol":
                continue
            if name == "use":
                group = self.expand(child, seen)
                if group is not None:
                    parent[index] = group
                    self.changed = True
                    continue
            self.inline(child, seen)

    def expand(self, use, seen):
        href = use.get("href") or use.get(_XLINK_HREF) or ""
        target = self.ids.get(href[1:]) if href.startswith("#") else None
        if target is None or href in seen:
            return None

        group = ET.Element(self.ns + "g")
        for key, value in use.attrib.items():
            if key not in (
                "x",
                "y",
                "width",
                "height",
                "href",
                _XLINK_HREF,
                "transform",
            ):
                group.set(key, value)
        transform = use.get("transform") or ""
        x, y = _number(use.get("x", 0)), _number(use.get("y", 0))
        if x or y:
            transform = "{0} translate({1:g},{2:g})".format(transform, x, y)
        if transform.strip():
            group.set("transform", transform.strip())

        clone = copy.deepcopy(target)
        for element in clone.iter():
            if _local(element.tag) not in _PAINT_SERVERS:
                element.attrib.pop("id", None)
        if _local(target.tag) == "symbol":
            body = ET.SubElement(group, self.ns + "g")
            for key, value in clone.attrib.items():
                if key not in _SYMBOL_GEOMETRY:
                    body.set(key, value)
            fit = _fit_transform(target, use)
            if fit:
                body.set("transform", fit)
            body.extend(list(clone))
        else:
            group.append(clone)
        self.inline(group, seen + (href,))
        group.tail = use.tail
        return group

    def drop_symbols(self, parent):
        for child in list(parent):
            if _local(child.tag) == "symbol":
                parent.remove(child)
                self.changed = True
            else:
                self.drop_symbols(child)

    def push_text_style(self, element, inherited):
        style = _style(element)
        own = {}
        for prop in _INHERITED:
            value = style.get(prop, element.get(prop))
            if value is not None:
                own[prop] = value
        if _local(element.tag) == "text":
            for prop, value in inherited.items():
                if prop not in own:
                    element.set(prop, value)
                    self.changed = True
            return
        merged = dict(inherited, **own) if own else inherited
        for child in element:
            self.push_text_style(child, merged)


def prepare(text):
    """Return ``(svg_text, changed)``; unchanged input comes back verbatim."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError(
            "not well-formed SVG (it needs one <svg> root): {0}".format(exc))
    if _local(root.tag) != "svg":
        raise ValueError(
            "expected an <svg> root element, got <{0}>".format(_local(root.tag))
        )

    rewriter = _Rewriter(root)
    rewriter.inline(root, ())
    rewriter.drop_symbols(root)
    rewriter.push_text_style(root, {})
    box = _viewbox(root)
    if box and not root.get("width") and not root.get("height"):
        root.set("width", "{0:g}".format(box[2]))
        root.set("height", "{0:g}".format(box[3]))
        rewriter.changed = True

    if not rewriter.changed:
        return text, False
    return ET.tostring(root, encoding="unicode"), True
