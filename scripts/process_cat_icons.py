import os
import numpy as np
from PIL import Image
from scipy import ndimage

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'custom-icons', 'Close')  # original icon artwork (not shipped in this repo)
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'site', 'cat-icons')
os.makedirs(OUT, exist_ok=True)
slug = {
    'Productivity': 'productivity',
    'Finance & Payments': 'finance-payments',
    'Developer Tools': 'developer-tools',
    'search & web': 'search-web',
    'shopping & prices': 'shopping-prices',
    'AI & Models': 'ai-models',
    'Communication': 'communication',
}
for name, s in slug.items():
    im = Image.open(os.path.join(SRC, name + '.png')).convert('RGB')
    a = np.asarray(im).astype(np.int16)
    white = a.min(axis=2) > 235
    black = a.max(axis=2) < 25
    bg = white | black
    lab, n = ndimage.label(bg)
    border = set(np.unique(np.concatenate([lab[0, :], lab[-1, :], lab[:, 0], lab[:, -1]])))
    border.discard(0)
    bgmask = np.isin(lab, list(border))
    fg = ~bgmask
    fg = ndimage.binary_erosion(fg, iterations=1)
    alpha = (fg * 255).astype(np.uint8)
    out = Image.fromarray(np.dstack([np.asarray(im), alpha]), 'RGBA')
    out = out.crop(out.getbbox())
    w, h = out.size
    p = int(max(w, h) * 0.04)
    canvas = Image.new('RGBA', (w + 2 * p, h + 2 * p), (0, 0, 0, 0))
    canvas.paste(out, (p, p))
    canvas.thumbnail((256, 256), Image.LANCZOS)
    path = os.path.join(OUT, s + '.png')
    canvas.save(path, optimize=True)
    print(s, canvas.size, os.path.getsize(path) // 1024, 'KB')
# contact sheet on the site's pale tile colour for visual check
files = [slug[k] for k in slug]
sheet = Image.new('RGB', (256 * len(files), 256), (238, 245, 250))
for i, s in enumerate(files):
    ic = Image.open(os.path.join(OUT, s + '.png'))
    sheet.paste(ic, (256 * i + (256 - ic.width) // 2, (256 - ic.height) // 2), ic)
sheet.save(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'cat-icons-contact.png'))
print('contact sheet saved')
