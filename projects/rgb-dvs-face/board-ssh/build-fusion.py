"""Embed the separately testable fusion module in the hash-verified compositor."""
from pathlib import Path

root = Path(__file__).resolve().parent
target = root / 'dual-hdmi.py'
text = target.read_text(encoding='utf-8')
start, end = '# BEGIN EVENT FUSION\n', '# END EVENT FUSION\n'
if start in text:
    a = text.index(start)
    b = text.index(end, a) + len(end)
else:
    a = b = text.index('def start_compositor(')
text = (text[:a] + start + (root / 'fusion-runtime.py').read_text(encoding='utf-8')
        + '\n' + (root / 'dvs-fast.py').read_text(encoding='utf-8')
        + '\n' + (root / 'event-blobs.py').read_text(encoding='utf-8')
        + '\n' + (root / 'dvs_activity.py').read_text(encoding='utf-8')
        + '\n' + (root / 'stereo-event.py').read_text(encoding='utf-8')
        + '\n' + (root / 'fusion-worker.py').read_text(encoding='utf-8')
        + '\n' + (root / 'fusion-process.py').read_text(encoding='utf-8')
        + '\n' + (root / 'dvs-parallel.py').read_text(encoding='utf-8')
        + '\n' + end + '\n\n' + text[b:].lstrip('\n'))
start, end = '# BEGIN HDMI LAYOUT\n', '# END HDMI LAYOUT\n'
if start in text:
    a = text.index(start)
    b = text.index(end, a) + len(end)
else:
    a = b = text.index('def start_compositor(')
text = text[:a] + start + (root / 'hdmi-layout.py').read_text(encoding='utf-8') + '\n' + end + '\n\n' + text[b:].lstrip('\n')
start, end = '# BEGIN RGB PROCESS\n', '# END RGB PROCESS\n'
if start in text:
    a=text.index(start); b=text.index(end,a)+len(end)
else:a=b=text.index('def start_compositor(')
text=text[:a]+start+(root/'rgb-process.py').read_text(encoding='utf-8')+'\n'+end+'\n'+text[b:]
target.write_text(text, encoding='utf-8', newline='\n')
start, end = '# BEGIN HDMI VIDEO\n', '# END HDMI VIDEO\n'
if start in text:
    a=text.index(start); b=text.index(end,a)+len(end)
else:a=b=text.index('def start_compositor(')
text=text[:a]+start+(root/'hdmi-video.py').read_text(encoding='utf-8')+'\n'+end+'\n\n'+text[b:]
target.write_text(text, encoding='utf-8', newline='\n')
print('Embedded event fusion into dual-hdmi.py')
