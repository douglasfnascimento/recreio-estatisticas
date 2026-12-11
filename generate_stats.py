#!/usr/bin/env python3
"""Coleta somente leitura do Disqus. Python 3.11+, sem dependências externas."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
import html
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


class StatsError(Exception):
    """Mensagem segura: não inclui URL da requisição nem credenciais."""


class StatsRetryLater(StatsError):
    """Falha transitória; uma preparação pode continuar na próxima execução."""


def timestamp(value: str) -> datetime:
    if not isinstance(value, str):
        raise StatsError('A API devolveu uma data inválida.')
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        raise StatsError('A API devolveu uma data inválida.') from None
    # O formato createdAt do Disqus pode omitir o sufixo de fuso; representa UTC.
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)


def iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def public_url(value) -> str:
    if not isinstance(value, str) or not value:
        return ''
    try:
        parsed = urlsplit(value)
    except ValueError:
        return ''
    return value if parsed.scheme in ('https', 'http') and parsed.hostname and not parsed.username and not parsed.password else ''


def disqus_url(value, avatar=False) -> str:
    url = public_url(value)
    if not url:
        return ''
    parsed = urlsplit(url)
    hosts = ('disqus.com', 'disquscdn.com', 'gravatar.com') if avatar else ('disqus.com',)
    if not any(parsed.hostname == host or parsed.hostname.endswith('.' + host) for host in hosts):
        return ''
    return parsed._replace(scheme='https').geturl()


class DisqusClient:
    def __init__(self, secret: str = '', public_key: str = '', request_limit: int = 400):
        if not secret and not public_key:
            raise StatsError('Configure DISQUS_API_SECRET ou DISQUS_API_KEY no ambiente. Nenhum arquivo foi atualizado.')
        self.credentials = {'api_secret': secret} if secret else {'api_key': public_key}
        self.request_limit = request_limit
        self.requests = 0
        self.remaining = None

    def get(self, endpoint: str, parameters: dict) -> dict:
        # Endpoints fixos; o coletor não executa POST, moderação ou alterações de threads.
        if endpoint not in ('forums/listPosts', 'threads/details', 'forums/listThreads', 'posts/details'):
            raise StatsError('Endpoint não permitido.')
        url = 'https://disqus.com/api/3.0/' + endpoint + '.json?' + urlencode({**parameters, **self.credentials})
        for attempt in range(3):
            if self.remaining is not None and self.remaining <= 0:
                raise StatsRetryLater('Cota da API esgotada; continuar na próxima execução.')
            self.requests += 1
            if self.requests > self.request_limit:
                raise StatsError('Limite de requisições desta execução atingido; resultado anterior preservado.')
            try:
                request = Request(url, headers={'User-Agent': 'Recreio-Estatisticas/1.0', 'Accept': 'application/json'})
                with urlopen(request, timeout=25) as response:
                    payload = json.loads(response.read())
                    remaining = response.headers.get('X-Ratelimit-Remaining', '')
                    if remaining.isdigit():
                        self.remaining = int(remaining)
            except HTTPError as error:
                status = error.code
                if attempt < 2 and (status == 429 or 500 <= status <= 599):
                    retry = error.headers.get('Retry-After', '')
                    time.sleep(min(30, int(retry)) if retry.isdigit() else 2 ** (attempt + 1))
                    continue
                failure = StatsRetryLater if status == 429 or status >= 500 else StatsError
                raise failure(f'Disqus respondeu HTTP {status}; resultado anterior preservado.') from None
            except (URLError, TimeoutError, OSError, json.JSONDecodeError):
                if attempt < 2:
                    time.sleep(2 ** (attempt + 1))
                    continue
                raise StatsRetryLater('Não foi possível consultar o Disqus; resultado anterior preservado.') from None
            if not isinstance(payload, dict) or type(payload.get('code')) is not int:
                raise StatsError('Resposta inválida do Disqus.')
            if payload['code'] != 0:
                # Não ecoar response: mensagens do serviço podem conter a URL/chave enviada.
                raise StatsError(f'A API do Disqus recusou a consulta (código {payload["code"]}).')
            return payload
        raise StatsError('Consulta ao Disqus não concluída.')


class FixtureClient:
    def __init__(self, fixture: dict):
        self.fixture = fixture
        self.calls = []

    def get(self, endpoint: str, parameters: dict) -> dict:
        self.calls.append((endpoint, parameters))
        if endpoint == 'threads/details':
            return {'code': 0, 'response': self.fixture.get('threads', {}).get(str(parameters['thread']), {})}
        index = int(parameters.get('cursor', '0'))
        try:
            return self.fixture['pages'][index]
        except (KeyError, IndexError, TypeError):
            raise StatsError('Fixture de paginação incompleta.') from None


def collect_stats(client, forum: str, end: datetime, timezone_name: str = 'America/Fortaleza', max_pages: int = 300) -> dict:
    if not re.fullmatch(r'[A-Za-z0-9-]+', forum):
        raise StatsError('Shortname do fórum inválido.')
    try:
        local_timezone = ZoneInfo(timezone_name)
    except (ValueError, KeyError):
        raise StatsError('Fuso horário inválido.') from None
    end = end.astimezone(timezone.utc)
    start = end - timedelta(days=7)
    comments = 0
    hours = [0] * 24
    authors, thread_counts = Counter(), Counter()
    author_names, author_profiles, thread_data = {}, {}, {}
    seen_ids, seen_cursors = set(), set()
    cursor = None
    for _ in range(max_pages):
        parameters = {'forum': forum, 'limit': 100, 'order': 'asc', 'since': iso(start), 'include': 'approved', 'related': 'thread'}
        if cursor is not None:
            parameters['cursor'] = cursor
        payload = client.get('forums/listPosts', parameters)
        rows, paging = payload.get('response'), payload.get('cursor')
        if payload.get('code') != 0 or not isinstance(rows, list) or not isinstance(paging, dict) or type(paging.get('hasNext')) is not bool:
            raise StatsError('Resposta de paginação inválida; resultado anterior preservado.')
        for post in rows:
            if not isinstance(post, dict) or not isinstance(post.get('id'), (str, int)) or isinstance(post['id'], bool):
                raise StatsError('Comentário com identificador inválido.')
            identifier = str(post['id'])
            if not identifier or identifier in seen_ids:
                continue
            seen_ids.add(identifier)
            if type(post.get('isApproved')) is not bool:
                raise StatsError('Estado de aprovação inválido na resposta.')
            if any(key in post and type(post[key]) is not bool for key in ('isSpam', 'isDeleted')):
                raise StatsError('Estado de moderação inválido na resposta.')
            if not post['isApproved'] or post.get('isDeleted') is True or post.get('isSpam') is True:
                continue
            created = timestamp(post.get('createdAt'))
            if not start <= created < end:
                continue
            thread = post.get('thread')
            thread_id = str(thread.get('id', '')) if isinstance(thread, dict) else str(thread or '')
            if not thread_id:
                raise StatsError('Comentário sem discussão identificável.')
            comments += 1
            hours[created.astimezone(local_timezone).hour] += 1
            thread_counts[thread_id] += 1
            if isinstance(thread, dict):
                thread_data[thread_id] = thread
            author = post.get('author')
            if isinstance(author, dict) and not author.get('isAnonymous') and author.get('id') not in (None, '', 0, '0'):
                author_id = str(author['id'])
                name = author.get('name') or author.get('username') or 'Comentarista sem nome'
                if not isinstance(name, str):
                    raise StatsError('Nome de comentarista inválido.')
                authors[author_id] += 1
                author_names[author_id] = html.unescape(name)
                profile = author_profiles.setdefault(author_id, {})
                profile_url = disqus_url(author.get('profileUrl'))
                avatar = author.get('avatar')
                avatar_url = disqus_url(avatar.get('cache') or avatar.get('permalink'), avatar=True) if isinstance(avatar, dict) else ''
                if profile_url:
                    profile['profileUrl'] = profile_url
                if avatar_url:
                    profile['avatar'] = avatar_url
        if not paging['hasNext']:
            break
        following = paging.get('next')
        if not isinstance(following, str) or not following or following in seen_cursors or following == cursor:
            raise StatsError('Cursor repetido ou ausente; coleta incompleta.')
        seen_cursors.add(following)
        cursor = following
    else:
        raise StatsError('Limite de páginas atingido; coleta incompleta, resultado anterior preservado.')
    longest = {'title': '', 'url': '', 'comments': 0}
    if thread_counts:
        winner = min(thread_counts, key=lambda key: (-thread_counts[key], key))
        thread = thread_data.get(winner, {})
        if not thread.get('title'):
            payload = client.get('threads/details', {'forum': forum, 'thread': winner})
            thread = payload.get('response')
            if payload.get('code') != 0 or not isinstance(thread, dict):
                raise StatsError('Não foi possível identificar a discussão mais ativa.')
        title = thread.get('title') or 'Discussão sem título'
        if not isinstance(title, str):
            raise StatsError('Título de discussão inválido.')
        longest = {'title': html.unescape(title), 'url': public_url(thread.get('link')), 'comments': thread_counts[winner]}
    ranking = sorted(authors, key=lambda key: (-authors[key], author_names[key].casefold(), key))[:15]
    return {
        'schemaVersion': 1, 'updatedAt': iso(end), 'timezone': timezone_name,
        'window': {'startAt': iso(start), 'endAt': iso(end), 'days': 7, 'kind': 'rolling'},
        'totals': {'comments': comments, 'activeCommenters': len(authors), 'longestThread': longest, 'peakHour': max(range(24), key=lambda hour: hours[hour])},
        'byHour': [sum(hours[i:i + 2]) for i in range(0, 24, 2)],
        'topCommenters': [{'name': author_names[key], 'comments': authors[key], **author_profiles[key]} for key in ranking],
    }


def write_stats(target: Path, stats: dict) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + '.tmp')
    temporary.write_text(json.dumps(stats, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(target)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('public/stats.json'))
    parser.add_argument('--fixture', type=Path, help='Dados fictícios locais; nunca usada automaticamente.')
    args = parser.parse_args()
    try:
        forum = os.environ.get('DISQUS_FORUM', 'recreio')
        timezone_name = os.environ.get('STATS_TIMEZONE', 'America/Fortaleza')
        max_pages = int(os.environ.get('DISQUS_MAX_PAGES', '300'))
        if not 1 <= max_pages <= 300:
            raise StatsError('DISQUS_MAX_PAGES deve estar entre 1 e 300.')
        if args.fixture:
            fixture = json.loads(args.fixture.read_text(encoding='utf-8'))
            client = FixtureClient(fixture)
            end = timestamp(fixture['asOf'])
        else:
            client = DisqusClient(os.environ.get('DISQUS_API_SECRET', ''), os.environ.get('DISQUS_API_KEY', ''))
            end = datetime.now(timezone.utc)
        stats = collect_stats(client, forum, end, timezone_name, max_pages)
        if args.fixture:
            stats['demo'] = True
        write_stats(args.output, stats)
        (args.output.parent / '.nojekyll').touch()
        (args.output.parent / 'index.html').write_text('<!doctype html><html lang="pt-BR"><meta charset="utf-8"><title>Estatísticas do Recreio</title><h1>Estatísticas do Recreio</h1><p>Atualizado em ' + html.escape(stats['updatedAt']) + '</p><a href="stats.json">Abrir stats.json</a></html>', encoding='utf-8')
        print('stats.json atualizado com sucesso. Apenas dados agregados foram gravados.')
        return 0
    except StatsError as error:
        print(str(error), file=sys.stderr)
    except (ValueError, KeyError, OSError):
        print('Falha ao preparar as estatísticas; confira a configuração e os arquivos. Nenhuma resposta da API foi registrada em log.', file=sys.stderr)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
