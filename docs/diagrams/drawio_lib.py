# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""Write plain draw.io diagrams: boxes, arrows, short labels.

Each <name>.gen.py describes one diagram and calls write(). write() saves
<name>.drawio beside the generator. render.sh exports the SVG with the
draw.io CLI. One idea per diagram, few boxes, readable at page width.
"""

from __future__ import annotations

import html
from pathlib import Path

# Plain palette: light fills, dark text, one accent per role.
FILL = {
    "host": "#dae8fc",    # USB host side
    "board": "#d5e8d4",   # the board and its software
    "net": "#ffe6cc",     # the AVB network
    "kernel": "#e1d5e7",  # kernel and drivers
    "note": "#f5f5f5",    # captions and side notes
    "bad": "#f8cecc",     # a failing path
    "good": "#d5e8d4",    # a fixed path
    "plain": "#ffffff",
}


def _v(label: str) -> str:
    """A plain-text label: <br> or a newline starts a line."""
    return html.escape(label.replace("<br>", "\n"), quote=True).replace("\n", "&#xa;")


class Diagram:
    def __init__(self, name: str, width: int = 900, height: int = 400):
        self.name = name
        self.width = width
        self.height = height
        self.cells: list[str] = []
        self.ids: set[str] = set()

    def box(self, ident, label, x, y, w=160, h=60, kind="plain", rounded=True, bold=False, font=14):
        style = (f"rounded={1 if rounded else 0};html=0;fontFamily=Helvetica;fillColor={FILL[kind]};"
                 f"strokeColor=#333333;fontColor=#000000;fontSize={font};"
                 f"{'fontStyle=1;' if bold else ''}")
        self._vertex(ident, label, x, y, w, h, style)
        return ident

    def group(self, ident, label, x, y, w, h, kind="note"):
        style = (f"rounded=1;html=0;fontFamily=Helvetica;fillColor={FILL[kind]};strokeColor=#666666;"
                 "dashed=1;verticalAlign=top;align=left;spacingLeft=8;fontSize=13;fontStyle=1;fontColor=#000000;")
        self._vertex(ident, label, x, y, w, h, style)
        return ident

    def text(self, ident, label, x, y, w=200, h=30, font=13, align="center"):
        style = (f"text;html=0;fontFamily=Helvetica;align={align};verticalAlign=middle;"
                 f"fontSize={font};fontColor=#000000;")
        self._vertex(ident, label, x, y, w, h, style)
        return ident

    def arrow(self, src, dst, label="", both=False, dashed=False, color="#333333", extra=""):
        ident = f"e{len(self.cells)}"
        style = (f"edgeStyle=orthogonalEdgeStyle;rounded=0;html=0;fontFamily=Helvetica;strokeColor={color};strokeWidth=2;"
                 f"fontSize=12;fontColor=#000000;verticalAlign=bottom;endArrow=block;endSize=8;startSize=8;"
                 f"{'startArrow=block;' if both else ''}{'dashed=1;' if dashed else ''}{extra}")
        self.cells.append(
            f'<mxCell id="{ident}" value="{_v(label)}" style="{style}" edge="1" '
            f'parent="1" source="{src}" target="{dst}"><mxGeometry relative="1" as="geometry"/></mxCell>')

    def _vertex(self, ident, label, x, y, w, h, style):
        if ident in self.ids:
            raise ValueError(f"{self.name}: duplicate id {ident}")
        self.ids.add(ident)
        self.cells.append(
            f'<mxCell id="{ident}" value="{_v(label)}" style="{style}" vertex="1" '
            f'parent="1"><mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/></mxCell>')

    def xml(self) -> str:
        body = "".join(self.cells)
        return ('<mxfile host="drawio_lib.py"><diagram id="d" name="' + html.escape(self.name) + '">'
                f'<mxGraphModel dx="{self.width}" dy="{self.height}" grid="0" gridSize="10" guides="1" '
                'tooltips="1" connect="1" arrows="1" fold="1" page="0" pageScale="1" '
                f'pageWidth="{self.width}" pageHeight="{self.height}" math="0" shadow="0" background="#ffffff"><root>'
                '<mxCell id="0"/><mxCell id="1" parent="0"/>' + body +
                '</root></mxGraphModel></diagram></mxfile>\n')

    def write(self, here: str) -> Path:
        out = Path(here).resolve().parent / f"{self.name}.drawio"
        out.write_text(self.xml(), encoding="utf-8")
        return out
