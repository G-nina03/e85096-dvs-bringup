from pathlib import Path

base=Path(__file__).resolve().parent
start,end='# BEGIN PROJECT JPEG\n','# END PROJECT JPEG\n'
code=(base/'jpeg-codec.py').read_text(encoding='utf-8')
for name in ('ov-stream.py','dual-hdmi.py'):
    file=base/name
    text=file.read_text(encoding='utf-8')
    if start in text:
        a=text.index(start); b=text.index(end,a)+len(end)
    else:
        a=b=text.index('from pathlib import Path')+len('from pathlib import Path\n')
    file.write_text(text[:a]+start+code+'\n'+end+'\n'+text[b:].lstrip('\n'),encoding='utf-8',newline='\n')
