"""Consulta avulsa de leitura; não escreve stats.json nem altera o cache."""
from collections import Counter
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import html, json, os
from generate_stats import DisqusClient, StatsError, iso, timestamp, disqus_url

end = datetime.now(timezone.utc).replace(microsecond=0)
tz = ZoneInfo('America/Fortaleza')
start = end.astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
client = DisqusClient(secret=os.environ.get('DISQUS_API_SECRET', ''), request_limit=100)
counts, names, profiles = Counter(), {}, {}
seen_posts, seen_cursors = set(), set()
cursor, total, anonymous = None, 0, 0
try:
    for page in range(100):
        params = {'forum':'recreio','since':iso(start),'order':'asc','limit':100,'include':'approved'}
        if cursor: params['cursor'] = cursor
        payload = client.get('forums/listPosts', params)
        rows = payload.get('response')
        if not isinstance(rows, list): raise StatsError('Resposta sem lista de comentários.')
        for post in rows:
            pid = str(post.get('id', ''))
            if not pid or pid in seen_posts: continue
            seen_posts.add(pid)
            if not start <= timestamp(post.get('createdAt')) < end: continue
            if post.get('isApproved') is not True or post.get('isDeleted') or post.get('isSpam'): continue
            total += 1
            author = post.get('author') or {}
            aid = str(author.get('id') or '')
            if not aid or aid == '0' or author.get('isAnonymous'):
                anonymous += 1
                continue
            counts[aid] += 1
            names[aid] = html.unescape(author.get('name') or author.get('username') or 'sem nome')
            profiles[aid] = disqus_url(author.get('profileUrl'))
        page_cursor = payload.get('cursor') or {}
        if not page_cursor.get('hasNext'): break
        following = page_cursor.get('next')
        if not following or following in seen_cursors: raise StatsError('Paginação incompleta/repetida.')
        seen_cursors.add(following)
        cursor = following
    else: raise StatsError('Dia incompleto: limite de páginas atingido.')
    ranking = [{'name':names[k],'comments':v,'profileUrl':profiles[k]} for k,v in sorted(counts.items(),key=lambda item:(-item[1],names[item[0]].casefold(),item[0]))]
    result = {'timezone':'America/Fortaleza','startAt':iso(start),'endAt':iso(end),'totalComments':total,'activeCommenters':len(counts),'anonymousComments':anonymous,'requests':client.requests,'ranking':ranking}
    print('RESULTADO_HOJE=' + json.dumps(result,ensure_ascii=False))
except StatsError as error:
    raise SystemExit(str(error)) from None
