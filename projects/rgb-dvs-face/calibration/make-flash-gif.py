"""Make a two-frame tablet-friendly version of the fixed calibration target."""
from pathlib import Path

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parent
SCALE = 4
SIZE = (210*SCALE, 297*SCALE)
FRAMES = []
for gray in (8, 119):
    image = Image.new('RGB', SIZE, 'white')
    draw = ImageDraw.Draw(image)
    for row in range(11):
        for col in range(4):
            cx = (42 + (2*col+row%2)*18)*SCALE
            cy = (51 + row*18)*SCALE
            radius = 4.5*SCALE
            draw.ellipse((cx-radius,cy-radius,cx+radius,cy+radius),
                         fill=(gray,gray,gray))
    draw.line((30*SCALE,270*SCALE,130*SCALE,270*SCALE),fill='black',width=2)
    for x in (30,130):
        draw.line((x*SCALE,267*SCALE,x*SCALE,273*SCALE),fill='black',width=2)
    FRAMES.append(image)

output = ROOT/'target-flash.gif'
FRAMES[0].save(output,save_all=True,append_images=FRAMES[1:],duration=[80,80],
               loop=0,disposal=2,optimize=False)
print(output)
