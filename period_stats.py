#!/usr/bin/env python3
"""Índice mínimo e retomável para estatísticas de 7, 30 e 365 dias."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import html
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from zoneinfo import ZoneInfo

from generate_stats import DisqusClient, StatsError, disqus_url, iso, public_url, timestamp, write_stats

PERIODS = {'week': 7, 'month': 30, 'year': 365}


def integer(value):
    return type(value) is int and 0 <= value <= 9007199254740991


def identifier(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)) or not str(value):
        raise StatsError('Identificador inválido na API.')
    return str(value)


def paging(payload):
    rows, cursor = payload.get('response'), payload.get('cursor')
    if payload.get('code') != 0 or not isinstance(rows, list) or not isinstance(cursor, dict) or type(cursor.get('hasNext')) is not bool:
        raise StatsError('Paginação inválida na API.')
    following = cursor.get('next') if cursor['hasNext'] else None
    if cursor['hasNext'] and (not isinstance(following, str) or not following):
        raise StatsError('Cursor ausente na API.')
    return rows, following


def open_state(path: Path, forum: str, end: datetime):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript('''
      CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS comments (id TEXT PRIMARY KEY, created INTEGER NOT NULL, author TEXT, thread TEXT NOT NULL);
      CREATE INDEX IF NOT EXISTS comments_created ON comments(created);
      CREATE TABLE IF NOT EXISTS authors (id TEXT PRIMARY KEY, name TEXT NOT NULL, profile TEXT NOT NULL, avatar TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS threads (id TEXT PRIMARY KEY, title TEXT NOT NULL, url TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS cursors (value TEXT PRIMARY KEY);
    ''')
    meta = dict(db.execute('SELECT key,value FROM meta'))
    if meta and (meta.get('version') != '1' or meta.get('forum') != forum):
        db.close()
        raise StatsError('O índice salvo pertence a outra versão ou fórum.')
    if not meta:
        values = {'version': '1', 'forum': forum, 'cutoff': iso(end - timedelta(days=365)), 'oldest': iso(end), 'complete': '0', 'cursor': ''}
        with db:
            db.executemany('INSERT INTO meta VALUES (?,?)', values.items())
    return db


def setmeta(db, **values):
    db.executemany('INSERT OR REPLACE INTO meta VALUES (?,?)', ((key, str(value)) for key, value in values.items()))


def save_thread(db, row):
    tid = identifier(row.get('id'))
    title = row.get('title') or ''
    if not isinstance(title, str):
        raise StatsError('Título inválido na API.')
    db.execute('''INSERT INTO threads VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET
      title=CASE WHEN excluded.title!='' THEN excluded.title ELSE threads.title END,
      url=CASE WHEN excluded.url!='' THEN excluded.url ELSE threads.url END''', (tid, html.unescape(title).strip(), public_url(row.get('link'))))
    return tid


def save_post(db, post, start: datetime, end: datetime):
    if not isinstance(post, dict):
        raise StatsError('Comentário inválido na API.')
    pid = identifier(post.get('id'))
    created = timestamp(post.get('createdAt'))
    if type(post.get('isApproved')) is not bool or any(key in post and type(post[key]) is not bool for key in ('isDeleted', 'isSpam')):
        raise StatsError('Estado de moderação inválido na API.')
    if not post['isApproved'] or post.get('isDeleted') or post.get('isSpam'):
        db.execute('DELETE FROM comments WHERE id=?', (pid,))
        return created
    if not start <= created < end:
        return created
    thread = post.get('thread')
    tid = save_thread(db, thread) if isinstance(thread, dict) else identifier(thread)
    author = post.get('author')
    aid = None
    if isinstance(author, dict) and not author.get('isAnonymous') and author.get('id') not in (None, '', 0, '0'):
        aid = identifier(author['id'])
        name = author.get('name') or author.get('username') or 'Comentarista sem nome'
        if not isinstance(name, str):
            raise StatsError('Nome inválido na API.')
        avatar = author.get('avatar')
        image = disqus_url(avatar.get('cache') or avatar.get('permalink'), avatar=True) if isinstance(avatar, dict) else ''
        db.execute('''INSERT INTO authors VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,
          profile=CASE WHEN excluded.profile!='' THEN excluded.profile ELSE authors.profile END,
          avatar=CASE WHEN excluded.avatar!='' THEN excluded.avatar ELSE authors.avatar END''',
          (aid, html.unescape(name).strip(), disqus_url(author.get('profileUrl')), image))
    db.execute('INSERT OR REPLACE INTO comments VALUES (?,?,?,?)', (pid, int(created.timestamp()), aid, tid))
    return created


def all_time_threads(client, db, forum, end, max_pages=100):
    cursor, seen, counts = None, set(), {}
    with db:
        for _ in range(max_pages):
            parameters = {'forum': forum, 'limit': 100, 'order': 'desc'}
            if cursor:
                parameters['cursor'] = cursor
            rows, following = paging(client.get('forums/listThreads', parameters))
            for row in rows:
                if not isinstance(row, dict) or type(row.get('isDeleted')) is not bool or not integer(row.get('posts')):
                    raise StatsError('Contagem histórica inválida na API.')
                if not row['isDeleted']:
                    tid = save_thread(db, row)
                    counts[tid] = row['posts']
            if not following:
                break
            if following == cursor or following in seen:
                raise StatsError('Cursor histórico repetido.')
            seen.add(following)
            cursor = following
        else:
            raise StatsError('Lista histórica de discussões incompleta.')
    rows = sorted(((tid, count) for tid, count in counts.items() if count), key=lambda row: (-row[1], row[0]))
    top = thread_rows(db, rows[:15])
    return {'status': 'ready', 'updatedAt': iso(end), 'window': {'startAt': None, 'endAt': iso(end), 'days': None, 'kind': 'all'},
            'totals': {'comments': sum(counts.values()), 'activeCommenters': None, 'activeThreads': len(rows),
                       'longestThread': top[0] if top else {'title': '', 'url': '', 'comments': 0}}, 'topThreads': top}


def refresh_week(client, db, forum, end, max_pages=200):
    start = end - timedelta(days=7)
    cursor, seen = None, set()
    # A troca da semana só ocorre se a leitura completa terminar; falha reverte a transação.
    with db:
        db.execute('DELETE FROM comments WHERE created>=?', (int(start.timestamp()),))
        for _ in range(max_pages):
            parameters = {'forum': forum, 'limit': 100, 'order': 'asc', 'include': 'approved', 'related': 'thread', 'since': iso(start)}
            if cursor:
                parameters['cursor'] = cursor
            rows, following = paging(client.get('forums/listPosts', parameters))
            for post in rows:
                save_post(db, post, start, end)
            if not following:
                break
            if following == cursor or following in seen:
                raise StatsError('Cursor semanal repetido.')
            seen.add(following)
            cursor = following
        else:
            raise StatsError('Semana incompleta; publicação anterior preservada.')
        setmeta(db, syncedAt=iso(end))


def backfill(client, db, forum, end, max_pages=300, max_seconds=480):
    meta = dict(db.execute('SELECT key,value FROM meta'))
    if meta['complete'] == '1':
        return
    start, oldest = timestamp(meta['cutoff']), timestamp(meta['oldest'])
    cursor = meta['cursor'] or None
    began = time.monotonic()
    for page in range(max_pages):
        # Reservar margem para retries; o limite vale por execução, não por período.
        if time.monotonic() - began >= max_seconds or getattr(client, 'requests', 0) >= getattr(client, 'request_limit', 400) - 10:
            break
        parameters = {'forum': forum, 'limit': 100, 'order': 'desc', 'include': 'approved', 'related': 'thread', 'since': iso(start)}
        if cursor:
            parameters['cursor'] = cursor
        rows, following = paging(client.get('forums/listPosts', parameters))
        with db:
            dates = [save_post(db, post, start, end) for post in rows]
            if dates:
                oldest = min(oldest, *dates)
            if following:
                if following == cursor or db.execute('SELECT 1 FROM cursors WHERE value=?', (following,)).fetchone():
                    raise StatsError('Cursor de preparação repetido.')
                db.execute('INSERT INTO cursors VALUES (?)', (following,))
            setmeta(db, cursor=following or '', oldest=iso(oldest), complete='0' if following else '1')
        if (page + 1) % 25 == 0:
            print(f'Preparação: {page + 1} páginas nesta execução; cobertura até {iso(oldest)}.', flush=True)
        if not following:
            break
        cursor = following


def thread_rows(db, rows):
    result = []
    for tid, count in rows:
        saved = db.execute('SELECT title,url FROM threads WHERE id=?', (tid,)).fetchone()
        title, url = saved if saved else ('Discussão sem título', '')
        result.append({'title': title or 'Discussão sem título', 'url': url, 'comments': count})
    return result


def period_summary(db, end, days, tz):
    start = end - timedelta(days=days)
    meta = dict(db.execute('SELECT key,value FROM meta'))
    window = {'startAt': iso(start), 'endAt': iso(end), 'days': days, 'kind': 'rolling'}
    fresh_week = days == 7 and meta.get('syncedAt') and timestamp(meta['syncedAt']) >= end
    if not fresh_week and meta['complete'] != '1' and timestamp(meta['oldest']) > start:
        return {'status': 'collecting', 'window': window, 'coverageStartAt': meta['oldest']}
    bounds = (int(start.timestamp()), int(end.timestamp()))
    where = 'created>=? AND created<?'
    count, active = db.execute('SELECT count(*),count(DISTINCT author) FROM comments WHERE ' + where, bounds).fetchone()
    threads = db.execute('SELECT thread,count(*) AS n FROM comments WHERE ' + where + ' GROUP BY thread ORDER BY n DESC,thread', bounds).fetchall()
    people = db.execute('''SELECT a.name,count(*) AS n,a.profile,a.avatar FROM comments c JOIN authors a ON a.id=c.author
      WHERE c.created>=? AND c.created<? GROUP BY a.id ORDER BY n DESC,a.name COLLATE NOCASE,a.id LIMIT 15''', bounds).fetchall()
    top = thread_rows(db, threads[:15])
    result = {'status': 'ready', 'updatedAt': iso(end), 'window': window,
              'totals': {'comments': count, 'activeCommenters': active, 'activeThreads': len(threads),
                         'longestThread': top[0] if top else {'title': '', 'url': '', 'comments': 0}},
              'topCommenters': [{'name': name, 'comments': n, **({'profileUrl': profile} if profile else {}), **({'avatar': avatar} if avatar else {})} for name, n, profile, avatar in people],
              'topThreads': top}
    if days == 7:
        hours = [0] * 24
        for (created,) in db.execute('SELECT created FROM comments WHERE ' + where, bounds):
            hours[datetime.fromtimestamp(created, timezone.utc).astimezone(tz).hour] += 1
        result['totals']['peakHour'] = max(range(24), key=lambda hour: hours[hour])
        result['byHour'] = [sum(hours[i:i + 2]) for i in range(0, 24, 2)]
    return result


def collect_periods(client, state, forum, end, timezone_name='America/Fortaleza', max_pages=300):
    if not re.fullmatch(r'[A-Za-z0-9-]+', forum):
        raise StatsError('Shortname inválido.')
    end = end.astimezone(timezone.utc).replace(microsecond=0)
    tz = ZoneInfo(timezone_name)
    db = open_state(Path(state), forum, end)
    try:
        overall = all_time_threads(client, db, forum, end)
        refresh_week(client, db, forum, end)
        backfill(client, db, forum, end, max_pages)
        periods = {key: period_summary(db, end, days, tz) for key, days in PERIODS.items()}
        if periods['week']['status'] != 'ready':
            raise StatsError('A preparação ainda não cobriu a semana; publicação anterior preservada.')
        with db:
            setmeta(db, syncedAt=iso(end))
            db.execute('DELETE FROM comments WHERE created<?', (int((end - timedelta(days=365)).timestamp()),))
            db.execute('DELETE FROM authors WHERE id NOT IN (SELECT DISTINCT author FROM comments WHERE author IS NOT NULL)')
        periods['all'] = overall
        week = periods['week']
        return {'schemaVersion': 1, 'updatedAt': iso(end), 'timezone': timezone_name, 'window': week['window'],
                'totals': week['totals'], 'byHour': week['byHour'], 'topCommenters': week['topCommenters'],
                'topThreads': week['topThreads'], 'periods': periods}
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', type=Path, default=Path('.state/ledger.sqlite'))
    parser.add_argument('--output', type=Path, default=Path('public/stats.json'))
    args = parser.parse_args()
    try:
        client = DisqusClient(os.environ.get('DISQUS_API_SECRET', ''), os.environ.get('DISQUS_API_KEY', ''))
        data = collect_periods(client, args.state, os.environ.get('DISQUS_FORUM', 'recreio'), datetime.now(timezone.utc), os.environ.get('STATS_TIMEZONE', 'America/Fortaleza'))
        write_stats(args.output, data)
        (args.output.parent / 'index.html').write_text('<!doctype html><html lang="pt-BR"><meta charset="utf-8"><title>Estatísticas do Recreio</title><h1>Estatísticas do Recreio</h1><a href="stats.json">Abrir stats.json</a></html>')
        print('Estatísticas publicáveis. Períodos: ' + ', '.join(key + '=' + value['status'] for key, value in data['periods'].items()))
        return 0
    except StatsError as error:
        print(str(error), file=sys.stderr)
    except (ValueError, KeyError, OSError, sqlite3.Error):
        print('Falha ao preparar os períodos; publicação anterior preservada.', file=sys.stderr)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
