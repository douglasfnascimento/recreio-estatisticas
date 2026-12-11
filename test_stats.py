import copy
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from generate_stats import DisqusClient, FixtureClient, StatsError, collect_stats, main, timestamp

ROOT = Path(__file__).resolve().parent


class StatsTests(unittest.TestCase):
    def setUp(self):
        self.fixture = json.loads((ROOT / 'fixtures/comments.json').read_text())
        self.end = timestamp(self.fixture['asOf'])

    def collect(self, fixture=None, **kwargs):
        self.client = FixtureClient(fixture or self.fixture)
        return collect_stats(self.client, 'recreio', self.end, **kwargs)

    def test_cursor_window_timezone_duplicates_and_public_aggregate(self):
        stats = self.collect()
        self.assertEqual(stats['totals']['comments'], 5)
        self.assertEqual(stats['totals']['activeCommenters'], 2)
        self.assertEqual(stats['totals']['peakHour'], 21)
        self.assertEqual(stats['byHour'], [0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 3, 1])
        self.assertEqual(stats['totals']['longestThread']['comments'], 4)
        self.assertEqual(stats['totals']['longestThread']['title'], 'Futebol & conversa')
        self.assertEqual(stats['topCommenters'], [{'name': 'Ana', 'comments': 3}, {'name': 'Bruno', 'comments': 1}])
        self.assertEqual(len(self.client.calls), 2)
        self.assertEqual(self.client.calls[0][1]['since'], '2026-12-04T15:00:00Z')
        self.assertEqual(self.client.calls[1][1]['cursor'], '1')
        encoded = json.dumps(stats)
        for value in ('nao-publicar@example.invalid', '192.0.2.1', 'Não publicar o texto', 'email', 'ipAddress'):
            self.assertNotIn(value, encoded)

    def test_empty_week_has_no_fabricated_thread(self):
        fixture = {'pages': [{'code': 0, 'cursor': {'hasNext': False}, 'response': []}]}
        stats = self.collect(fixture)
        self.assertEqual(stats['totals']['comments'], 0)
        self.assertEqual(stats['totals']['activeCommenters'], 0)
        self.assertEqual(stats['topCommenters'], [])
        self.assertEqual(sum(stats['byHour']), 0)
        self.assertEqual(stats['totals']['longestThread'], {'title': '', 'url': '', 'comments': 0})

    def test_public_profiles_and_avatars_are_https_and_untrusted_hosts_are_ignored(self):
        author = self.fixture['pages'][0]['response'][0]['author']
        author.update(profileUrl='http://disqus.com/by/ana/', avatar={'cache': 'http://c.disquscdn.com/uploads/ana.jpg'})
        row = self.collect()['topCommenters'][0]
        self.assertEqual(row['profileUrl'], 'https://disqus.com/by/ana/')
        self.assertEqual(row['avatar'], 'https://c.disquscdn.com/uploads/ana.jpg')
        author.update(profileUrl='https://disqus.com.evil.invalid/ana', avatar={'cache': 'javascript:alert(1)'})
        row = self.collect()['topCommenters'][0]
        self.assertNotIn('profileUrl', row)
        self.assertNotIn('avatar', row)

    def test_weekly_ranking_has_twenty_people_instead_of_five(self):
        template = self.fixture['pages'][0]['response'][0]
        rows = []
        for i in range(25):
            row = copy.deepcopy(template)
            row.update(id=str(i), author={'id': str(100 + i), 'name': f'Pessoa {i:02}', 'profileUrl': f'https://disqus.com/by/pessoa{i}/'})
            rows.append(row)
        fixture = {'pages': [{'code': 0, 'cursor': {'hasNext': False}, 'response': rows}]}
        stats = self.collect(fixture)
        self.assertEqual(stats['totals']['activeCommenters'], 25)
        self.assertEqual(len(stats['topCommenters']), 20)
        self.assertEqual(stats['topCommenters'][0]['name'], 'Pessoa 00')
        self.assertEqual(stats['topCommenters'][-1]['name'], 'Pessoa 19')

    def test_homonyms_use_user_id_and_anonymous_are_not_unique_profiles(self):
        self.fixture['pages'][0]['response'][1]['author']['name'] = 'Ana'
        self.fixture['pages'][1]['response'][0]['author']['name'] = 'Ana'
        stats = self.collect()
        self.assertEqual(stats['totals']['activeCommenters'], 2)
        self.assertEqual(len(stats['topCommenters']), 2)
        self.assertEqual([row['comments'] for row in stats['topCommenters']], [3, 1])

    def test_repeated_cursor_does_not_publish_partial_counts(self):
        self.fixture['pages'][1]['cursor'] = {'hasNext': True, 'next': '1'}
        with self.assertRaisesRegex(StatsError, 'Cursor repetido'):
            self.collect()

    def test_page_budget_aborts_incomplete_scan(self):
        with self.assertRaisesRegex(StatsError, 'Limite de páginas'):
            self.collect(max_pages=1)

    def test_deleted_spam_and_pending_comments_are_excluded(self):
        self.fixture['pages'][0]['response'][0]['isDeleted'] = True
        self.fixture['pages'][0]['response'][2]['isSpam'] = True
        stats = self.collect()
        self.assertEqual(stats['totals']['comments'], 3)

    def test_malformed_moderation_state_fails(self):
        self.fixture['pages'][0]['response'][0]['isSpam'] = 'false'
        with self.assertRaisesRegex(StatsError, 'moderação inválido'):
            self.collect()

    def test_thread_details_are_only_read_when_winner_metadata_is_missing(self):
        for page in self.fixture['pages']:
            for post in page['response']:
                if isinstance(post['thread'], dict):
                    post['thread'] = post['thread']['id']
        self.fixture['threads'] = {'A': {'title': 'Nome da discussão', 'link': 'https://recreiobr.blogspot.com/um-post.html'}}
        stats = self.collect()
        self.assertEqual(stats['totals']['longestThread']['title'], 'Nome da discussão')
        self.assertEqual(self.client.calls[-1][0], 'threads/details')

    def test_failed_scan_preserves_existing_file(self):
        broken = copy.deepcopy(self.fixture)
        broken['pages'][1]['cursor'] = {'hasNext': True, 'next': '1'}
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'stats.json'
            target.write_text('arquivo anterior')
            fixture = Path(directory) / 'fixture.json'
            fixture.write_text(json.dumps(broken))
            with patch('sys.argv', ['generate_stats.py', '--fixture', str(fixture), '--output', str(target)]), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(), 1)
            self.assertEqual(target.read_text(), 'arquivo anterior')

    def test_secret_is_never_in_error_message(self):
        secret = 'segredo-ficticio-que-nao-deve-aparecer'
        client = DisqusClient(secret=secret)
        failure = HTTPError('https://disqus.com/api?api_secret=' + secret, 403, 'forbidden', {}, None)
        with patch('generate_stats.urlopen', side_effect=failure):
            with self.assertRaises(StatsError) as raised:
                client.get('forums/listPosts', {'forum': 'recreio'})
        self.assertNotIn(secret, str(raised.exception))
        self.assertIn('403', str(raised.exception))
        failure.close()


if __name__ == '__main__':
    unittest.main()
