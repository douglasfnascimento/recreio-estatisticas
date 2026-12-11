"""Consulta de thread por URL, somente GET, sem publicar nem criar comentários."""
import json, os, re
from urllib.parse import quote
from generate_stats import DisqusClient, StatsError
url = 'https://recreiobr.blogspot.com/2026/12/post-de-teste.html'
client = DisqusClient(secret=os.environ.get('DISQUS_API_SECRET', ''), request_limit=3)
try:
    data = client.get('threads/details', {'forum':'recreio', 'thread:link':url})
    row = data.get('response')
    if not isinstance(row, dict): raise StatsError('Resposta inválida.')
    result = {key:row.get(key) for key in ('id','forum','title','link','slug','posts','identifiers','createdAt','isClosed','isDeleted')}
    slug = row.get('slug') or ''
    if slug and re.fullmatch(r'[A-Za-z0-9_-]+',slug):
        result['discussionUrl'] = 'https://disqus.com/home/discussion/recreio/' + quote(slug,safe='') + '/'
    print('RESULTADO_THREAD=' + json.dumps(result,ensure_ascii=False))
except StatsError as e:
    raise SystemExit(str(e)) from None
