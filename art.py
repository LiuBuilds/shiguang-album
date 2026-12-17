from functools import lru_cache

from PySide6.QtCore import QByteArray, Qt, QRectF, QSize
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

INK = "#192841"
BLUE = "#356df3"
ICONS = {
    "map": '<path d="M20 10c0 6-8 12-8 12S4 16 4 10a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="2.8"/>',
    "video": '<rect x="2" y="5" width="14" height="14" rx="3"/><path d="m16 10 6-4v12l-6-4z"/>',
    "people": '<circle cx="9" cy="7" r="4"/><path d="M2 21v-2a7 6 0 0 1 14 0v2M16 4a4 4 0 0 1 0 7m2 3q4 1 4 7"/>',
    "time": '<rect x="3" y="4" width="18" height="17" rx="4"/><path d="M7 2v4m10-4v4M3 10h18m-13 5h3m3 0h2"/>',
    "spark": '<path d="M10 4Q11 13 19 14Q11 15 10 23Q9 15 1 14Q9 13 10 4ZM19 1v7M15.5 4.5h7"/>',
    "album": '<rect x="3" y="6" width="18" height="15" rx="3"/><path d="M6 2h12M3 18l5-5 4 4 3-3 6 5"/><circle cx="15.5" cy="10.5" r="1"/>',
    "folder": '<path d="M2 7Q2 4 5 4h5l2.5 3H19q3 0 3 3v8q0 2-3 2H5q-3 0-3-3Z"/>',
    "copy": '<rect x="8" y="8" width="13" height="13" rx="3"/><path d="M4 16Q2.5 16 2.5 13V6q0-3 3-3h8q2.5 0 2.5 2"/>',
    "review": '<circle cx="12" cy="12" r="9"/><path d="M9 9a3 3 0 1 1 5 2c-1 1-2 1-2 3m0 3v.2"/>',
    "check": '<path d="m5 12 4 4L19 6"/>',
    "plus": '<path d="M12 4v16M4 12h16"/>',
    "search": '<circle cx="10" cy="10" r="7"/><path d="m15.5 15.5 5 5"/>',
    "lock": '<rect x="5" y="10" width="14" height="11" rx="3"/><path d="M8 10V7a4 4 0 1 1 8 0v3m-4 5v2"/>',
    "back": '<path d="m14 5-7 7 7 7"/>',
    "grid": ''.join(f'<rect x="{x}" y="{y}" width="7" height="7" rx="1.5"/>' for x in [3,14] for y in [3,14]),
    "refresh": '<path d="M20 10a8 8 0 1 0-1 7M20 4v6h-6"/>',
    "more": '<path stroke-width="3.2" d="M5 12h.1m6.9 0h.1m6.9 0h.1"/>',
    "edit": '<path d="m4 16-1 5 5-1L21 7l-4-4ZM14 6l4 4"/>',
}
MARK = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
<defs><linearGradient id="b" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#5799ff"/><stop offset="1" stop-color="#354add"/></linearGradient></defs>
<rect x="1" y="1" width="62" height="62" rx="18" fill="url(#b)"/>
<circle cx="43" cy="19" r="6" fill="#ffdc97"/>
<path d="M10 43 23 25Q26 21 29 25L47 49H17Q11 49 10 43" fill="white"/>
<path d="M30 49 43 32Q46 28 49 32L55 42Q53 49 47 49" fill="#a4ddff"/></svg>"""
HERO = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 180">
<defs><linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">
<stop stop-color="#78b5ff"/><stop offset="1" stop-color="#e7f5ff"/></linearGradient></defs>
<ellipse cx="159" cy="160" rx="106" ry="9" fill="#e4eaf8"/>
<g transform="rotate(-14 107 92)"><rect x="47" y="38" width="112" height="110" rx="14" fill="#fff" stroke="#e7ebfa" stroke-width="2"/>
<rect x="54" y="45" width="98" height="86" rx="9" fill="#ffd7b2"/><circle cx="78" cy="71" r="12" fill="#fff4c9"/>
<path d="M54 104Q76 84 115 88L114 130H61Q54 130 54 123" fill="#fd997a"/></g>
<g transform="rotate(14 209 92)"><rect x="152" y="38" width="112" height="110" rx="14" fill="#fff" stroke="#e7ebfa" stroke-width="2"/>
<rect x="159" y="45" width="98" height="86" rx="9" fill="#b7eeea"/><path d="M181 120Q218 66 257 86V123Q257 131 249 131H174" fill="#57b7af"/></g>
<rect x="89" y="12" width="138" height="144" rx="16" fill="#dce4f5" opacity=".6"/>
<rect x="89" y="8" width="138" height="144" rx="16" fill="white" stroke="#e4ecfd" stroke-width="2"/>
<rect x="98" y="17" width="120" height="114" rx="10" fill="url(#sky)"/>
<circle cx="185" cy="47" r="15" fill="#fff0b8"/>
<path d="M98 94 129 57Q134 51 139 57L199 131H108Q98 131 98 121" fill="#4478eb"/>
<path d="M129 131 178 78Q183 72 188 78L218 110V121Q218 131 208 131Z" fill="#2655c9"/>
<path d="M264 6Q265 21 280 22Q265 23 264 38Q263 23 248 22Q263 21 264 6M41 23Q42 31 50 32Q42 33 41 41Q40 33 32 32Q40 31 41 23" fill="#608eff"/></svg>"""

def render(svg, width, height):
    pm = QPixmap(width, height)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(0, 0, width, height))
    painter.end()
    return pm


@lru_cache(maxsize=80)
def icon(name, color="#647694"):
    svg = MARK if name == "mark" else (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        f'stroke="{color}" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round">'
        + ICONS[name] + '</svg>')
    result = QIcon()
    for size in (20, 24, 32, 48, 64):
        result.addPixmap(render(svg, size, size))
    return result


def save_icon(path):
    from PIL import Image
    from io import BytesIO
    from PySide6.QtCore import QBuffer, QIODevice
    data = QBuffer()
    data.open(QIODevice.WriteOnly)
    render(MARK, 256, 256).save(data, "PNG")
    Image.open(BytesIO(bytes(data.data()))).save(path, format="ICO", sizes=[
        (n, n) for n in [16, 24, 32, 48, 64, 128, 256]])
