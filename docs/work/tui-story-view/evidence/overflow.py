import json, sys
from urllib.parse import urlparse
items = json.load(open(sys.argv[1]))['data']['items']
cols = int(sys.argv[2])
sidebar = max(cols // 4, 30)
text_width = cols - sidebar - 1 - 2  # contentStyle Width(contentWidth) with Padding(0, 1)
over = 0
for i in items:
    a = i.get('analysis') or {}
    parts = []
    if i.get('source_name'): parts.append(i['source_name'])
    st = i.get('source_type')
    if st == 'rss': parts.append(urlparse(i['url']).netloc.removeprefix('www.'))
    parts.append('12h')
    m = a.get('metrics') or {}
    if st == 'reddit':
        if m.get('score'): parts.append(f"↑{m['score']}")
        if m.get('num_comments'): parts.append(f"{m['num_comments']}c")
    if st == 'rss' and (a.get('metadata') or {}).get('content_length'): parts.append('4.2k chars')
    if a.get('kind'): parts.append(a['kind'])
    if a.get('title_only'): parts.append('title only')
    if 8 + len(' | '.join(parts)) > text_width: over += 1
print(f'cols={cols} text_width={text_width} listed_rows={len(items)} meta_line_over_width={over}')
