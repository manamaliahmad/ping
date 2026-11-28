import re

import os
SITE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'site')
cats = {
    'Productivity': 'productivity',
    'Finance &amp; Payments': 'finance-payments',
    'Developer Tools': 'developer-tools',
    'Search &amp; Web': 'search-web',
    'Shopping &amp; Prices': 'shopping-prices',
    'AI &amp; Models': 'ai-models',
    'Communication': 'communication',
}
h = open(SITE + '/index.html').read()
for cat, slug in cats.items():
    anchor = 'data-cat-link="' + cat + '"'
    i = h.find(anchor)
    assert i > 0, 'anchor missing: ' + cat
    m = re.search(r'<span class="tile-circle">.*?</span>', h[i:], re.S)
    assert m, 'circle missing: ' + cat
    img = '<img class="tile-img" src="cat-icons/' + slug + '.png" alt="">'
    h = h[:i + m.start()] + img + h[i + m.end():]
    print('replaced', cat)
open(SITE + '/index.html', 'w').write(h)

css = open(SITE + '/styles.css').read()
add = '\n.tile-img{width:60px;height:60px;object-fit:contain}\n.tile.active .tile-img{filter:drop-shadow(0 2px 6px rgba(0,29,57,.35))}\n@media (max-width:700px){.tile-img{width:52px;height:52px}}\n'
if '.tile-img' not in css:
    open(SITE + '/styles.css', 'w').write(css + add)
    print('css updated')
else:
    print('css already has tile-img')
print('done')
