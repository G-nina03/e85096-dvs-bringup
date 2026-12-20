"""Pixel-exact comparison to the original glyph renderer, including clipping."""
import runpy,pathlib,numpy as np
api=runpy.run_path(str(pathlib.Path(__file__).with_name('dual-hdmi.py')),run_name='text_test')
def original(image,text,x,y,color,scale):
    for letter in text.upper():
        glyph=np.array(list(api['_FONT'].get(letter,api['_FONT'][' '])))=='1'
        glyph=np.repeat(np.repeat(glyph.reshape(5,3),scale,0),scale,1)
        if y>=0 and x>=0 and y+5*scale<=image.shape[0] and x+3*scale<=image.shape[1]:
            image[y:y+5*scale,x:x+3*scale][glyph]=color
        x+=4*scale
for scale in [1,2,3,5]:
    for x,y in [(-17,3),(0,0),(6,13),(130,10),(4,-1),(5,77)]:
        for text in ['EV LEFT 120 PX/S','RECORDED RGB / LIVE DVS BENCHMARK','','? test']:
            a=np.full((80,150),127,np.uint32);b=a.copy()
            original(a,text,x,y,0xffccaa11,scale)
            api['fusion_text'](b,text,x,y,0xffccaa11,scale)
            assert np.array_equal(a,b),(scale,x,y,text)
assert api['fusion_text_mask'].cache_info().maxsize==256
print('PASS: cached text equals original pixels, unknown glyphs, clipping and bounded cache')
