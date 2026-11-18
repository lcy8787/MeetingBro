"""Small static SVG language: geometry and text only, with bounded dimensions."""
import math
import re
import xml.etree.ElementTree as ET

PALETTE = {'none', 'currentColor', '#ffffff', '#FFFFFF', '#E5E7EB', '#e5e7eb', '#1F2937', '#1f2937',
           '#2563EB', '#2563eb', '#0F766E', '#0f766e', '#4F46E5', '#4f46e5', '#B45309', '#b45309',
           '#475569', 'var(--accent-primary)', 'var(--accent-soft-bg)', 'var(--accent-border)'}
TAGS = {'svg', 'g', 'path', 'rect', 'circle', 'ellipse', 'line', 'polyline', 'polygon', 'text', 'tspan', 'title', 'desc'}
NUMERIC = {'x', 'y', 'x1', 'x2', 'y1', 'y2', 'cx', 'cy', 'r', 'rx', 'ry', 'width', 'height',
           'stroke-width', 'font-size', 'opacity', 'fill-opacity', 'stroke-opacity', 'dx', 'dy'}


def sanitize_svg(markup: str) -> str:
    if not markup or len(markup) > 24000 or re.search(r'<!|<\?', markup):
        return ''
    try:
        root = ET.fromstring(markup)
    except ET.ParseError:
        return ''
    def tag(element):
        # Only the SVG namespace and unnamespaced tags are accepted.
        return element.tag.removeprefix('{http://www.w3.org/2000/svg}')
    if tag(root) != 'svg' or len(list(root.iter())) > 200:
        return ''
    try:
        box = [float(x) for x in re.split(r'[\s,]+', root.attrib.get('viewBox', '').strip())]
        if len(box) != 4 or any(not math.isfinite(x) or abs(x) > 2000 for x in box) or not all(16 <= x <= 2000 for x in box[2:]):
            return ''
    except ValueError:
        return ''
    def clean(element):
        element.tag = tag(element)
        attrs = {}
        for key, value in element.attrib.items():
            if key in {'fill', 'stroke'} and value in PALETTE:
                attrs[key] = value
            elif key in NUMERIC and re.fullmatch(r'-?\d+(?:\.\d+)?', value) and abs(float(value)) <= 2000:
                if key not in {'opacity', 'fill-opacity', 'stroke-opacity'} or 0 <= float(value) <= 1:
                    attrs[key] = value
            elif key in {'d', 'points'} and len(value) <= 8000 and re.fullmatch(r'[MmZzLlHhVvCcSsQqTtAa\d\s,.+eE-]+', value):
                attrs[key] = value
            elif key == 'text-anchor' and value in {'start', 'middle', 'end'}:
                attrs[key] = value
            elif key == 'font-weight' and value in {'400', '500', '600', '700', 'bold', 'normal'}:
                attrs[key] = value
        element.attrib.clear()
        element.attrib.update(attrs)
        for child in list(element):
            if tag(child) not in TAGS or tag(child) == 'svg':
                element.remove(child)
            else:
                clean(child)
        if element.text:
            element.text = element.text[:2000]
        if element.tail:
            element.tail = element.tail[:2000]
    clean(root)
    root.set('xmlns', 'http://www.w3.org/2000/svg')
    root.set('viewBox', ' '.join(f'{x:g}' for x in box))
    root.set('role', 'img')
    return ET.tostring(root, encoding='unicode')
