"""Create the fixed OV5647/DVS calibration target as an A4 SVG."""
from pathlib import Path

root = Path(__file__).resolve().parent
spacing_mm = 18
rows, columns = 11, 4
cx0, cy0 = 42, 51
radius_mm = 4.5
circles = []
for row in range(rows):
    for column in range(columns):
        x = cx0 + (2 * column + row % 2) * spacing_mm
        y = cy0 + row * spacing_mm
        circles.append(f'<circle cx="{x}" cy="{y}" r="{radius_mm}" fill="#050505"/>')
svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="210mm" height="297mm"
viewBox="0 0 210 297">
<rect width="210" height="297" fill="white"/>
<text x="105" y="22" fill="black" text-anchor="middle"
font-family="sans-serif" font-size="7">OV5647 + DVS CALIBRATION  |  A4 100%</text>
<text x="105" y="32" fill="black" text-anchor="middle"
font-family="sans-serif" font-size="5">44-circle asymmetric grid  |  pitch 18 mm</text>
{''.join(circles)}
<path d="M 30 270 H 130 M 30 267 V 273 M 130 267 V 273"
stroke="black" fill="none" stroke-width="0.5"/>
<text x="80" y="279" text-anchor="middle" fill="black"
font-family="sans-serif" font-size="5">100 mm check after printing</text>
</svg>
'''
(root / 'target-a4.svg').write_text(svg, encoding='utf-8')
print(root / 'target-a4.svg')
