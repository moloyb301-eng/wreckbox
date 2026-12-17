"""sheet.py DIR [scale]: all screenshots in one picture"""
import sys, glob
from PIL import Image
fs = sorted(glob.glob(sys.argv[1] + '/[0-9]*.png')); W = 4; H = -(-len(fs) // W)
s = Image.new('RGB', (W * 326, H * 246), (255, 0, 255))
for i, f in enumerate(fs): s.paste(Image.open(f), (i % W * 326, i // W * 246))
s.save(sys.argv[1] + '/sheet.png'); print([f.split('/')[-1] for f in fs])
