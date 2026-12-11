import copy
from datetime import timedelta
import json
from pathlib import Path
import tempfile
import unittest

from generate_stats import StatsError, StatsRetryLater, iso, timestamp
from period_stats import backfill, collect_periods, open_state, paging, period_summary, refresh_week
from zoneinfo import ZoneInfo

END = timestamp('2026-12-11T15:00:00Z')


def post(pid, days, author='10', thread='A', likes=0, message='Não guardar este texto', url=''):
    data = {'id': str(pid), 'createdAt': iso(END - timedelta(days=days)), 'isApproved': True,
            'likes': likes,
            'author': {'id': author, 'name': 'Ana' if author == '10' else 'Pessoa ' + str(author), 'profileUrl': 'https://disqus.com/by/ana/', 'avatar': {'cache': 'https://c.disquscdn.com/ana.jpg'}, 'email': 'nao-publicar@example.invalid'},
            'thread': {'id': thread, 'title': 'Discussão ' + thread, 'link': 'https://recreiobr.blogspot.com/' + thread},
            'message': message, 'ipAddress': '192.0.2.1'}
    if url:
        data['url'] = url
    return data


class Client:
    def __init__(self):
        self.pages = [[post(1, 1), post(2, 8)], [post(3, 31, author='20', thread='B')], [post(4, 364, thread='C')]]
        self.fresh = [post(1, 1)]
        self.details = {}
        self.calls = []
        self.requests, self.request_limit = 0, 400

    def get(self, endpoint, params):
        self.calls.append((endpoint, params.copy()))
        self.requests += 1
        if endpoint == 'posts/details':
            pid = str(params['post'])
            if pid in self.details:
                return {'code': 0, 'response': self.details[pid]}
            for item in self.fresh + [p for page in self.pages for p in page]:
                if str(item['id']) == pid:
                    return {'code': 0, 'response': copy.deepcopy(item)}
            raise StatsError('Comentário não encontrado.')
        if endpoint == 'forums/listThreads':
            return {'code': 0, 'cursor': {'hasNext': False}, 'response': [
                {'id': 'A', 'title': 'Discussão A', 'link': 'https://recreiobr.blogspot.com/A', 'posts': 30000, 'isDeleted': False},
                {'id': 'B', 'title': 'Discussão B', 'link': 'https://recreiobr.blogspot.com/B', 'posts': 40000, 'isDeleted': False},
                {'id': 'C', 'title': 'Discussão C', 'link': 'https://recreiobr.blogspot.com/C', 'posts': 1, 'isDeleted': False},
                {'id': 'D', 'title': 'Excluída', 'posts': 99999, 'isDeleted': True}]}
        if params.get('order') != 'asc':
            raise AssertionError('Intervalos de comentários devem usar a ordem ascendente validada.')
        start = timestamp(params['since'])
        if start >= END - timedelta(days=7):
            return {'code': 0, 'cursor': {'hasNext': False}, 'response': [{**p, 'thread': p['thread']['id']} for p in self.fresh]}
        eligible = sorted([p for page in self.pages for p in page if timestamp(p['createdAt']) >= start], key=lambda p: timestamp(p['createdAt']))
        index = int(params.get('cursor', '0'))
        rows = eligible[index * 2:(index + 1) * 2]
        return {'code': 0, 'cursor': {'hasNext': (index + 1) * 2 < len(eligible), 'next': str(index + 1)}, 'response': [{**p, 'thread': p['thread']['id']} for p in rows]}



class PeriodTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'ledger.sqlite'
        self.client = Client()

    def collect(self, pages=300, end=END):
        return collect_periods(self.client, self.path, 'recreio', end, max_pages=pages)

    def test_periods_count_activity_in_window_not_thread_lifetime(self):
        data = self.collect()
        self.assertEqual([data['periods'][key]['totals']['comments'] for key in ('week', 'month', 'year', 'all')], [1, 2, 4, 70001])
        self.assertEqual(data['periods']['year']['totals']['activeCommenters'], 2)
        self.assertEqual(data['periods']['all']['topThreads'][0]['comments'], 40000)
        self.assertEqual(data['periods']['month']['topThreads'][0]['comments'], 2)
        self.assertIsNone(data['periods']['all']['totals']['activeCommenters'])
        self.assertEqual(sum(data['byHour']), data['totals']['comments'])

    def test_bootstrap_resumes_and_does_not_publish_partial_year(self):
        data = self.collect(pages=1)
        self.assertEqual(data['periods']['week']['status'], 'ready')
        self.assertEqual(data['periods']['month']['status'], 'ready')
        self.assertNotIn('totals', data['periods']['year'])
        data = self.collect(pages=1)
        self.assertEqual(data['periods']['month']['status'], 'ready')
        self.assertEqual(data['periods']['year']['status'], 'ready')
        cursors = [params.get('cursor') for name, params in self.client.calls if name == 'forums/listPosts' and timestamp(params['since']) < END - timedelta(days=300)]
        self.assertEqual(cursors, [None, '1'])
        self.assertEqual(data['periods']['year']['totals']['comments'], 4)

    def test_refresh_reconciles_recent_deletions_and_new_comments(self):
        self.collect()
        self.client.fresh = [post(5, .5, author='30')]
        data = self.collect(end=END + timedelta(hours=1))
        self.assertEqual(data['totals']['comments'], 1)
        self.assertEqual(data['periods']['year']['totals']['comments'], 4)
        self.assertEqual(data['topCommenters'][0]['profileUrl'], 'https://disqus.com/by/ana/')

    def test_week_is_current_even_before_backfill_covers_seven_days(self):
        data = self.collect(pages=0)
        self.assertEqual(data['periods']['week']['status'], 'ready')
        self.assertEqual(data['periods']['month']['status'], 'collecting')
        self.assertIsNone(data['periods']['month']['scannedThroughAt'])
        self.client.fresh.append(post(7, .1, author='70'))
        data = self.collect(pages=1, end=END + timedelta(minutes=30))
        self.assertEqual(data['totals']['comments'], 2)
        self.assertEqual(data['periods']['year']['status'], 'collecting')

    def test_state_contains_only_whitelisted_public_index_fields(self):
        data = self.collect()
        encoded = json.dumps(data)
        raw = self.path.read_bytes()
        for secret in ('nao-publicar@example.invalid', '192.0.2.1', 'Não guardar este texto'):
            self.assertNotIn(secret, encoded)
            self.assertNotIn(secret.encode(), raw)

    def test_missing_cursor_cannot_mark_a_period_complete(self):
        with self.assertRaises(StatsError):
            paging({'code': 0, 'response': [], 'cursor': {'hasNext': True}})

    def test_duplicate_comment_ids_do_not_inflate_totals(self):
        self.client.pages[1].append(copy.deepcopy(self.client.pages[0][0]))
        self.assertEqual(self.collect()['periods']['year']['totals']['comments'], 4)

    def test_backfill_time_budget_yields_without_losing_ready_week(self):
        self.collect(pages=0)
        db = open_state(self.path, 'recreio', END)
        self.addCleanup(db.close)
        calls = len(self.client.calls)
        backfill(self.client, db, 'recreio', END, max_seconds=0)
        self.assertEqual(len(self.client.calls), calls)
        self.assertEqual(period_summary(db, END, 7, ZoneInfo('America/Fortaleza'))['status'], 'ready')
        self.assertEqual(period_summary(db, END, 365, ZoneInfo('America/Fortaleza'))['status'], 'collecting')

    def test_out_of_range_api_page_cannot_publish_zero_month_or_year(self):
        original = self.client.get
        def wrong_side(endpoint, parameters):
            if endpoint == 'forums/listPosts' and timestamp(parameters['since']) < END - timedelta(days=300):
                return {'code': 0, 'cursor': {'hasNext': False}, 'response': [post(999, 400)]}
            return original(endpoint, parameters)
        self.client.get = wrong_side
        with self.assertRaisesRegex(StatsError, 'fora do intervalo'):
            self.collect()

    def test_long_interruption_invalidates_old_complete_windows(self):
        self.collect()
        self.client.fresh = [post(100, -7)]
        data = self.collect(pages=0, end=END + timedelta(days=8))
        self.assertEqual(data['totals']['comments'], 1)
        self.assertEqual(data['periods']['month']['status'], 'collecting')
        self.assertEqual(data['periods']['year']['status'], 'collecting')
        self.assertNotIn('totals', data['periods']['year'])

    def test_quota_during_year_keeps_ready_week_and_month_without_partial_year(self):
        original = self.client.get
        def quota(endpoint, parameters):
            if endpoint == 'forums/listPosts' and timestamp(parameters['since']) < END - timedelta(days=300):
                raise StatsRetryLater('Cota temporária')
            return original(endpoint, parameters)
        self.client.get = quota
        data = self.collect()
        self.assertEqual(data['periods']['week']['status'], 'ready')
        self.assertEqual(data['periods']['month']['status'], 'ready')
        self.assertEqual(data['periods']['year']['status'], 'collecting')
        self.assertNotIn('totals', data['periods']['year'])

    def test_state_from_another_forum_is_refused(self):
        self.collect()
        with self.assertRaises(StatsError):
            collect_periods(self.client, self.path, 'outro-forum', END)

    def test_failed_refresh_rolls_back_removal_of_previous_week(self):
        self.collect()
        db = open_state(self.path, 'recreio', END)
        self.addCleanup(db.close)
        original = self.client.get
        self.client.get = lambda endpoint, params: {'code': 0, 'response': [], 'cursor': {'hasNext': True}}
        with self.assertRaises(StatsError):
            refresh_week(self.client, db, 'recreio', END)
        self.client.get = original
        self.assertEqual(period_summary(db, END, 7, ZoneInfo('America/Fortaleza'))['totals']['comments'], 1)

    def test_repeated_backfill_cursor_does_not_mark_year_ready(self):
        self.collect(pages=1)
        db = open_state(self.path, 'recreio', END)
        self.addCleanup(db.close)
        self.client.get = lambda endpoint, params: {'code': 0, 'response': [], 'cursor': {'hasNext': True, 'next': '1'}}
        with self.assertRaises(StatsError):
            backfill(self.client, db, 'recreio', END)
        self.assertEqual(period_summary(db, END, 365, ZoneInfo('America/Fortaleza'))['status'], 'collecting')

    def test_upvoted_authors_and_top_comments_ranking(self):
        comments = [post(str(100 + i), 0.1 * (i + 1), author=str(200 + i), thread='A', likes=20 - i,
                         message=f'<p>Comentário {i} &amp; <b>opinião</b><br/>segunda linha</p>') for i in range(12)]
        comments[0]['likes'] = 10
        extra = post('999', 0.5, author='200', thread='A', likes=15, message='<p>Outro da mesma pessoa</p>')
        extra['raw_message'] = '<i>It&#x27;s</i> <b>raw</b>'
        zero = post('998', 0.2, author='300', thread='A', likes=0, message='<p>Sem curtidas</p>')
        self.client.fresh = comments + [extra, zero]
        self.client.pages = [[*comments, extra, zero, post('50', 20, author='201', thread='B', likes=30, message='<p>Mais curtido do mês</p>')]]
        data = self.collect()
        authors = data['periods']['week']['topUpvotedAuthors']
        self.assertEqual(len(authors), 10)
        self.assertEqual(authors[0]['name'], 'Pessoa 200')
        self.assertEqual(authors[0]['upvotes'], 25)
        self.assertNotIn('Pessoa 300', [a['name'] for a in authors])
        top = data['periods']['week']['topComments']
        self.assertEqual(len(top), 10)
        self.assertEqual(top[0]['upvotes'], 19)
        self.assertEqual(top[0]['text'], 'Comentário 1 & opinião\nsegunda linha')
        self.assertEqual(next(item for item in top if item['id'] == '999')['text'], "It's raw")
        self.assertEqual(top[0]['threadTitle'], 'Discussão A')
        self.assertEqual(top[0]['url'], 'https://recreiobr.blogspot.com/A#comment-101')
        self.assertEqual(data['topComments'], top)
        self.assertEqual(data['topUpvotedAuthors'], authors)
        detail_calls = [params['post'] for endpoint, params in self.client.calls if endpoint == 'posts/details']
        self.assertEqual(len(detail_calls), len(set(detail_calls)))

    def test_deleted_top_comment_is_skipped_on_details_check(self):
        c1 = post('11', 1, author='10', likes=25, message='<p>Apagado</p>')
        c2 = post('12', 2, author='20', likes=10, message='<p>Ativo</p>')
        self.client.fresh = [c1, c2]
        self.client.pages = [[c1, c2]]
        self.client.details['11'] = {**c1, 'isDeleted': True}
        data = self.collect()
        self.assertEqual([c['id'] for c in data['periods']['week']['topComments']], ['12'])

    def test_comment_messages_are_never_stored_in_sqlite_even_with_upvotes(self):
        secret_msg = 'Texto privado que nao deve ir para o sqlite'
        c = post('77', 1, author='10', likes=42, message=secret_msg)
        self.client.fresh = [c]
        self.client.pages = [[c]]
        data = self.collect()
        self.assertEqual(data['periods']['week']['topComments'][0]['text'], secret_msg)
        self.assertNotIn(secret_msg.encode(), self.path.read_bytes())

    def test_post_details_quota_error_does_not_fail_publish(self):
        c = post('88', 1, author='10', likes=15, message='<p>Teste</p>')
        self.client.fresh = [c]
        self.client.pages = [[c]]
        original = self.client.get
        def fail_details(endpoint, params):
            if endpoint == 'posts/details':
                raise StatsRetryLater('Cota temporária')
            return original(endpoint, params)
        self.client.get = fail_details
        data = self.collect()
        self.assertEqual(data['periods']['week']['status'], 'ready')
        self.assertEqual(data['periods']['week']['topComments'], [])
        self.assertEqual(data['periods']['week']['topUpvotedAuthors'][0]['upvotes'], 15)


if __name__ == '__main__':
    unittest.main()
