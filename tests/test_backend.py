import copy
import asyncio
from contextlib import closing
import json
import sqlite3
import tempfile
import time
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import httpx
import analytics
import database
import admin_stats
from backup_database import backup_database, verify_database
from config import KYIV
from schedule_service import (DAYS, ScheduleService, build_group_schedule, calendar_metadata,
                              is_lesson_active, parse_condition, valid_snapshot)
from teacher_hints import TeacherHintsService


def lesson(number='1', subject='Математика', week='1-4'):
    return dict(number=number, subject=subject, week=week, teacher='Тест Т.Т.', cabinet='101')


def snapshot():
    days = {day: [] for day in DAYS}
    days['середа'] = [lesson('7', week='1,3 (з 01.10.2026)')]
    days['понеділок'] = [lesson(subject='Захист України (1 група)'), lesson(subject='Захист України (2 група)'), lesson('2')]
    return {'ЕК(11)-24-03 | НТ-24-01': days}


class ScheduleTests(unittest.TestCase):
    def test_bells_match_all_eight_lessons_and_both_shift_durations(self):
        bells = json.loads((Path(__file__).resolve().parents[1] / 'static/data/bells.json').read_text(encoding='utf-8'))
        raw = {'ТЕСТ': {day: [lesson(str(i)) for i in range(1, 9)] for day in DAYS}}
        for first in (60, 80):
            for second in (60, 80):
                with self.subTest(first=first, second=second):
                    rows = build_group_schedule(raw, 'ТЕСТ', first, second, week=1, ignore_start=True)['понеділок']
                    self.assertEqual(len(rows), 8)
                    for i, row in enumerate(rows):
                        duration = first if i < 4 else second
                        start, end = bells[str(duration)][i]
                        if i >= 4:
                            offset = (first - second) * 4
                            start, end = [(datetime.strptime(value, '%H:%M') + timedelta(minutes=offset)).strftime('%H:%M') for value in (start, end)]
                        self.assertEqual(row['time'], f'{start} - {end}')
                        self.assertEqual((datetime.strptime(end, '%H:%M') - datetime.strptime(start, '%H:%M')).seconds // 60, duration)
                    self.assertEqual(rows[4]['time'].split(' - ')[0], '14:10' if first == 80 else '12:50')
        self.assertEqual(bells['80'][0], ['08:00', '09:20'])
        self.assertEqual(bells['60'], [
            ['08:00', '09:00'], ['09:10', '10:10'], ['10:30', '11:30'], ['11:40', '12:40'],
            ['12:50', '13:50'], ['14:00', '15:00'], ['15:10', '16:10'], ['16:20', '17:20']
        ])
        self.assertEqual(bells['80'][7], ['18:40', '20:00'])

    def test_response_cache_tracks_calendar_source_and_aliases(self):
        service = ScheduleService()
        raw = snapshot()
        now = datetime(2026, 10, 17, 8, 30, tzinfo=KYIV)
        days = next(iter(raw.values()))
        days['субота'] = [lesson()]
        raw['НТ-24-01'] = {day: [lesson('3')] for day in DAYS}
        service.install(raw, now.timestamp())
        group = service.canonical_group('нт 24 01')
        self.assertEqual(group, 'НТ-24-01')

        def response(at=now, stale=False):
            meta = {**service.metadata(), 'stale': stale}
            return service.schedule_response(group, 60, 60, None, None, meta, at)

        tag, body = response()
        self.assertIs(body, response()[1])
        self.assertEqual(len(json.loads(body)['data']['субота']), 2)
        self.assertEqual(response(stale=True)[0], tag)
        self.assertTrue(json.loads(response(stale=True)[1])['meta']['stale'])
        self.assertNotEqual(response(now.replace(hour=15))[0], tag)
        self.assertNotEqual(response(now + timedelta(days=1))[0], tag)
        service.install(snapshot(), now.timestamp())
        self.assertNotEqual(response()[0], tag)
        self.assertIsNone(service.canonical_group('unknown'))

    def test_stats_admission_year_excludes_school_entry_marker(self):
        self.assertEqual(admin_stats.parse_group('ЕК(11)-24-03'), ('ЕК', 2024))
        self.assertEqual(admin_stats.parse_group('ПІ-24-02'), ('ПІ', 2024))

    def test_lists_ranges_and_dates(self):
        for text, expected in [('1,3', {1, 3}), ('2,4', {2, 4}), ('1–4', {1, 2, 3, 4}), ('1\u20143;4', {1, 2, 3, 4}), ('1/3', {1, 3}), ('2 та 4', {2, 4})]:
            with self.subTest(text=text):
                weeks, start = parse_condition(text + ' (з 01.10.2026)')
                self.assertEqual(set(weeks), expected)
                self.assertEqual(start, date(2026, 10, 1))
        self.assertTrue(is_lesson_active('1,3 (з 01.10.2026)', 3, date(2026, 10, 14)))
        self.assertFalse(is_lesson_active('1,3 (з 01.10.2026)', 3, date(2026, 9, 16)))
        self.assertFalse(is_lesson_active('2,4 (з 01.10.2026)', 1, date(2026, 10, 14)))

    def test_unknown_conditions_never_become_always(self):
        for value in ('пізніше', '1,5', '4-1', '1,3 (з 31.02.2026)', '1 (після канікул)'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_condition(value)
        with self.assertRaises(ValueError):
            is_lesson_active('1 (з 01.10.2026)', 1)

    def test_real_regression_third_week_and_shared_group_identity(self):
        data = snapshot()
        built = build_group_schedule(data, 'ЕК(11)-24-03', 80, 60, monday=date(2026, 10, 12))
        self.assertEqual(built['середа'][0]['lesson'], 7)
        self.assertEqual(build_group_schedule(data, 'НТ-24-01', 80, 60, monday=date(2026, 10, 12)), built)
        self.assertEqual(build_group_schedule(data, 'ЕК(11)-24-03', 80, 60, monday=date(2026, 9, 14))['середа'], [])

    def test_group_blocks_merge_without_order_dependence_or_lost_subgroups(self):
        shared = {'понеділок': [lesson()], 'вівторок': [lesson('2', 'Спільна')]}
        own = {'вівторок': [lesson('2', 'Спільна'), lesson('3', 'Практика (1 група)'),
                            lesson('3', 'Практика (2 група)')]}
        for raw in ({'А/Б': shared, 'А': own}, {'А': own, 'А/Б': shared}):
            week = build_group_schedule(raw, 'А', 60, 60, week=1)
            self.assertEqual(len(week['понеділок']), 1)
            self.assertEqual([row['subject'] for row in week['вівторок']],
                             ['Спільна', 'Практика (1 група)', 'Практика (2 група)'])
            self.assertEqual(len(build_group_schedule(raw, 'Б', 60, 60, week=1)['вівторок']), 1)
            self.assertIsNone(build_group_schedule(raw, 'В', 60, 60, week=1))

    def test_term_gap_and_revalidated_spring_week(self):
        raw = {'А': {day: [lesson(week='1'), lesson('2', 'Другий слот', week='2-4')] for day in DAYS}}
        service = ScheduleService()
        def install(year,month,day):
            service.install(raw, datetime(year,month,day,12,tzinfo=KYIV).timestamp())
        install(2026,12,18)
        def week(monday):
            return service.build('А', 60, 60, monday=monday)
        self.assertTrue(week(date(2026,12,14))["п'ятниця"])
        for monday in (date(2026,12,21),date(2026,12,28),date(2027,1,4),date(2027,1,11)):
            self.assertFalse(any(week(monday).values()),monday)
        self.assertTrue(service.build('А', 60, 60, week=1, ignore_start=True)['понеділок'])
        install(2027,1,11)
        self.assertEqual([row['lesson'] for row in week(date(2027,1,11))['понеділок']], [1])
        self.assertEqual([row['lesson'] for row in week(date(2027,1,18))['понеділок']], [2])

    def test_only_exact_duplicates_removed_and_subgroup_context(self):
        raw = snapshot()
        rows = raw[next(iter(raw))]['понеділок']
        rows.extend([copy.deepcopy(rows[0]), lesson(subject='Захист України (1 група)', week='1,3'), lesson(subject='Хімія (1 група)')])
        result = build_group_schedule(raw, 'НТ-24-01', 80, 60, week=1, ignore_start=True)['понеділок']
        self.assertEqual(len(result), 5)
        self.assertEqual(result[0]['subgroup']['context'], result[1]['subgroup']['context'])
        self.assertNotEqual(result[0]['subgroup']['context'], result[3]['subgroup']['context'])

    def test_snapshot_validation_and_empty_days(self):
        self.assertTrue(valid_snapshot(snapshot()))
        self.assertTrue(valid_snapshot({'Група': {day: [] for day in DAYS[:5]}}))
        self.assertFalse(valid_snapshot({'Група': {'понеділок': []}}))
        self.assertTrue(valid_snapshot({'Група': {day: [] for day in DAYS}}))
        for value in ({'ТЕСТ': {'понеділок': [{}]}}, {'Група': {'невідомий': []}}, {}, {'Група': {'понеділок': [lesson('0')]}}, {'Група': {'понеділок': [lesson(week='невідомо')]}}):
            self.assertFalse(valid_snapshot(value))

    def test_saturday_sunday_monday_without_fixed_cutoff(self):
        raw = snapshot()
        raw[next(iter(raw))]['субота'] = [lesson('8')]
        saturday = datetime(2026, 10, 17, 15, 0, tzinfo=KYIV)
        data = build_group_schedule(raw, 'НТ-24-01', 80, 60, now=saturday)
        self.assertEqual(calendar_metadata(saturday, data)['default_monday'], '2026-10-12')
        self.assertEqual(calendar_metadata(saturday.replace(hour=19), data)['default_monday'], '2026-10-19')
        self.assertEqual(calendar_metadata(saturday.replace(hour=0), {**data, 'субота': []})['default_monday'], '2026-10-19')
        self.assertEqual(calendar_metadata(datetime(2026, 10, 18, tzinfo=KYIV), data)['default_monday'], '2026-10-19')
        self.assertEqual(calendar_metadata(datetime(2026, 10, 19, tzinfo=KYIV), data)['default_monday'], '2026-10-19')


class DatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'test.sqlite'
        self.patches = [patch.object(database, 'DB_PATH', str(self.path)), patch.object(analytics, 'DB_PATH', str(self.path))]
        for item in self.patches:
            item.start()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE analytics (id INTEGER PRIMARY KEY AUTOINCREMENT,timestamp TEXT NOT NULL,uid TEXT,group_name TEXT,endpoint TEXT,user_agent TEXT)')
            db.executemany('INSERT INTO analytics (timestamp,uid,group_name,endpoint,user_agent) VALUES (?,?,?,?,?)', [
                ('2026-10-14 10:00:00', 'synthetic-a', 'ПІ-24-01', '/api/schedule', 'test'),
                ('2026-10-14 10:01:00', 'synthetic-a', 'ПІ-24-02', '/api/schedule', 'test'),
                ('2026-10-14 10:02:00', 'synthetic-b', 'ПІ-24-02', '/api/schedule', 'test')])
            self.before = db.execute('SELECT * FROM analytics ORDER BY id').fetchall()
        await analytics.init_analytics_db()
        await analytics.start_writer()
        admin_stats._cache.clear()

    async def asyncTearDown(self):
        await analytics.stop_writer()
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    async def test_idempotent_migration_preserves_every_legacy_value(self):
        await analytics.init_analytics_db()
        with closing(sqlite3.connect(self.path)) as db, db:
            after = db.execute('SELECT id,timestamp,uid,group_name,endpoint,user_agent FROM analytics ORDER BY id').fetchall()
            self.assertEqual(after, self.before)
            self.assertEqual(db.execute('SELECT DISTINCT event_kind FROM analytics').fetchall(), [('legacy_request',)])
        backups = list((self.path.parent / 'backups').glob('*.sqlite'))
        self.assertEqual(len(backups), 1)
        with closing(sqlite3.connect(backups[0])) as db, db:
            self.assertEqual(db.execute('SELECT * FROM analytics ORDER BY id').fetchall(), self.before)

    async def test_wal_backup_and_restore(self):
        with closing(sqlite3.connect(self.path)) as live, live:
            live.execute('INSERT INTO analytics (timestamp,uid) VALUES (?,?)', ('2026-10-14', 'wal-synthetic'))
            live.commit()
            dest = backup_database(self.path, self.path.parent / 'verified.sqlite')
            with closing(sqlite3.connect(dest)) as db, db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM analytics').fetchone()[0], 4)
            self.assertTrue(verify_database(dest))

    async def test_refresh_distinct_from_views_and_global_uniques(self):
        with patch.object(analytics, 'datetime', wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 10, 14, 12, tzinfo=KYIV)
            analytics.record_request('synthetic-a', 'ПІ-24-02', '/api/schedule', event_kind='refresh')
            analytics.record_request('synthetic-c', 'ПІ-24-02', '/api/schedule', event_kind='view')
        await analytics._queue.join()
        rows = await admin_stats.daily_summaries()
        legacy = next(row for row in rows if row['event_kind'] == 'legacy_request')
        self.assertEqual((legacy['views'], legacy['users']), (3, 2))
        with patch.object(admin_stats, '_today', return_value=date(2026, 10, 14)):
            stats = await admin_stats._stats('1')
        self.assertEqual(stats['specialties'][0]['users'], 3)
        self.assertEqual(stats['courses'][0]['users'], 3)
        self.assertEqual(stats['totals']['views'], 4)

    async def test_rollup_is_not_in_writer_and_restart_catches_up_exactly_once(self):
        with patch.object(analytics, 'update_daily', wraps=analytics.update_daily) as rollup:
            analytics.record_request('same-user', 'ПІ-24-01', '/api/schedule', event_kind='view')
            analytics.record_request('same-user', 'ПІ-24-02', '/api/schedule', event_kind='view')
            analytics.record_request('same-user', 'ПІ-24-02', '/api/schedule', event_kind='interaction')
            analytics.record_request('', 'ПІ-24-02', '/api/schedule', event_kind='view')
            await analytics._queue.join()
            rollup.assert_not_called()
        # Simulate committed detail rows left behind after a process crash.
        with closing(sqlite3.connect(self.path)) as db:
            before = db.execute('SELECT last_id FROM analytics_rollup_state').fetchone()[0]
            upper = db.execute('SELECT MAX(id) FROM analytics').fetchone()[0]
            self.assertLess(before, upper)
        await analytics.init_analytics_db()
        await analytics.init_analytics_db()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT last_id FROM analytics_rollup_state').fetchone()[0], upper)
            self.assertEqual(db.execute("SELECT SUM(views), MAX(users) FROM analytics_daily WHERE group_name='*' AND event_kind='view'").fetchone(), (3, 1))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM analytics').fetchone()[0], 7)
        details = await admin_stats.detail_rows()
        self.assertEqual(len(details), 7)
        self.assertNotIn('uid', json.dumps(details))

    async def test_rollup_checkpoint_rolls_back_with_aggregate_and_can_retry(self):
        analytics.record_request('new-user', 'ПІ-24-01', '/api/schedule', event_kind='view')
        await analytics._queue.join()
        original = analytics.update_daily

        async def fail_after_update(db):
            await original(db)
            raise RuntimeError('simulated interrupted commit')

        with patch.object(analytics, 'update_daily', side_effect=fail_after_update):
            with self.assertRaises(RuntimeError):
                await analytics.refresh_daily()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT last_id FROM analytics_rollup_state').fetchone()[0], 3)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM analytics_daily WHERE event_kind='view'").fetchone()[0], 0)
        await asyncio.gather(analytics.refresh_daily(), analytics.refresh_daily())
        rows = await admin_stats.daily_summaries()
        self.assertEqual(next(r for r in rows if r['event_kind'] == 'view')['views'], 1)

    async def test_periodic_rollup_runs_without_new_writer_batch(self):
        await analytics.stop_writer()
        completed = asyncio.Event()
        original = analytics.refresh_daily

        async def observed_refresh():
            await original()
            completed.set()

        with patch.object(analytics, 'ROLLUP_INTERVAL', 0), patch.object(analytics, 'refresh_daily', side_effect=observed_refresh):
            await analytics.start_writer()
            await asyncio.wait_for(completed.wait(), 5)
            self.assertIsNotNone(analytics.writer_status()['last_rollup_success'])
            await analytics.stop_writer()

    async def test_rollup_error_is_reported_then_recovers_after_success(self):
        await analytics.stop_writer()
        completed = asyncio.Event()
        original = analytics.refresh_daily
        calls = 0

        async def failing_then_recovered():
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError('synthetic rollup failure')
            self.assertTrue(analytics.writer_status()['rollup_error'])
            await original()
            self.assertFalse(analytics.writer_status()['rollup_error'])
            self.assertIsNotNone(analytics.writer_status()['last_rollup_success'])
            analytics._rollup_stop.set()
            completed.set()

        with patch.object(analytics, 'ROLLUP_INTERVAL', 0), patch.object(analytics, 'refresh_daily', side_effect=failing_then_recovered):
            await analytics.start_writer()
            await asyncio.wait_for(completed.wait(), 5)
        await analytics.stop_writer()

    async def test_activity_receipt_validates_without_building_schedule(self):
        import main
        from activity_limits import ActivityLimits
        event = dict(uid='synthetic-action', group='ПІ-24-02', mode='standalone', event='interaction')
        with patch.object(main.schedule, 'groups', ['ПІ-24-02']), patch.object(main, 'activity_limits', ActivityLimits()), patch.object(main.schedule, 'build', side_effect=AssertionError('activity must not build schedules')):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='https://localhost') as client:
                self.assertEqual((await client.post('/api/activity', json=event, headers={'Origin':'https://localhost'})).status_code, 204)
                self.assertEqual((await client.post('/api/activity', json=event)).status_code, 204)
                self.assertEqual((await client.post('/api/activity', json=event, headers={'Origin':'https://foreign.invalid'})).status_code, 403)
                for invalid in ({**event,'event':'refresh'}, {**event,'group':'x'}, {**event,'group':'НЕІСНУЮЧА-ГРУПА'}, {**event,'mode':'unknown'}, {**event,'uid':'x'*129}, {**event,'uid':''}):
                    self.assertEqual((await client.post('/api/activity', json=invalid)).status_code, 422)
                with patch.object(analytics, 'record_request', return_value=False):
                    self.assertEqual((await client.post('/api/activity', json={**event,'uid':'queue-retry'})).status_code, 503)
                self.assertEqual((await client.post('/api/activity', json={**event,'uid':'queue-retry','group':'НЕІСНУЮЧА-ГРУПА'})).status_code, 422)
        await analytics._queue.join()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT endpoint,event_kind,display_mode FROM analytics WHERE uid='synthetic-action'").fetchall(), [('/api/schedule','interaction','standalone')])

    async def test_corrupt_refresh_retains_good_snapshot(self):
        service = ScheduleService()
        service.install(snapshot(), time.time())
        before = copy.deepcopy(service.raw)
        with patch('schedule_service.fetch_schedule_sync', return_value={'ТЕСТ': {'понеділок': [{}]}}):
            self.assertFalse(await service.refresh())
        self.assertEqual(service.raw, before)
        self.assertTrue(service.metadata()['stale'])
        self.assertEqual(service.diagnostics()['last_error_type'], 'ValueError')

    async def test_suspicious_shrink_needs_confirmation_and_supports_rollback(self):
        from schedule_service import RETRY_SECONDS
        service = ScheduleService()
        await service.load()
        full = snapshot()
        full['ІНША-ГРУПА'] = copy.deepcopy(next(iter(full.values())))
        reduced = snapshot()
        with patch('schedule_service.fetch_schedule_sync', return_value=full):
            self.assertTrue(await service.refresh())
        service.last_attempt = 0
        with patch('schedule_service.fetch_schedule_sync', return_value=reduced):
            self.assertFalse(await service.refresh())
            self.assertEqual(service.raw, full)
            self.assertTrue(service.metadata()['stale'])
            self.assertTrue(service.diagnostics()['pending_confirmation'])
            with closing(sqlite3.connect(self.path)) as db:
                self.assertEqual(json.loads(db.execute('SELECT data FROM schedule_snapshot').fetchone()[0]), full)
            service.last_attempt = 0
            service.pending_since -= RETRY_SECONDS + 1
            self.assertTrue(await service.refresh())
        self.assertEqual(service.raw, reduced)
        self.assertTrue(service.rollback_available)
        self.assertFalse(service.metadata()['stale'])
        await service.rollback()
        self.assertEqual(service.raw, full)
        self.assertTrue(service.metadata()['stale'])
        recovered = ScheduleService()
        await recovered.load()
        self.assertEqual(recovered.raw, full)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(json.loads(db.execute('SELECT data FROM schedule_snapshot_previous').fetchone()[0]), reduced)
            self.assertEqual(db.execute('SELECT id,timestamp,uid,group_name,endpoint,user_agent FROM analytics ORDER BY id').fetchall()[:3], self.before)

    async def test_missing_known_saturday_is_not_silently_an_empty_day(self):
        service = ScheduleService()
        await service.load()
        original = snapshot()
        service.install(original, time.time())
        missing = copy.deepcopy(original)
        del missing[next(iter(missing))]['субота']
        with patch('schedule_service.fetch_schedule_sync', return_value=missing):
            self.assertFalse(await service.refresh())
        self.assertEqual(service.raw, original)
        self.assertTrue(service.metadata()['stale'])
        self.assertIsNone(service.pending_fingerprint)

    async def test_corrupt_current_snapshot_recovers_previous_at_startup(self):
        service = ScheduleService()
        await service.load()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT INTO schedule_snapshot VALUES (1, ?, ?)', ('{}', time.time()))
            db.execute('INSERT INTO schedule_snapshot_previous VALUES (1, ?, ?)', (json.dumps(snapshot()), time.time()))
        recovered = ScheduleService()
        await recovered.load()
        self.assertEqual(recovered.raw, snapshot())
        self.assertTrue(recovered.metadata()['stale'])
        self.assertEqual(recovered.last_error_type, 'SnapshotRecovery')

    async def test_api_conditional_response_and_admin_protection(self):
        import main
        service = ScheduleService()
        service.install(snapshot(), time.time())
        with patch.object(main, 'schedule', service):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='http://localhost') as client:
                first = await client.get('/api/schedule', params={'group': 'НТ-24-01', 'event': 'view'})
                self.assertEqual(first.status_code, 200)
                self.assertEqual(set(first.json()['cycle']), {'1', '2', '3', '4'})
                self.assertEqual(first.json()['calendar']['config']['cycle_start'], '2026-08-31')
                self.assertEqual(first.json()['cycle']['1']['понеділок'][0]['time'], '08:00 - 09:00')
                checked = service.updated_at + 1
                service.updated_at = checked
                second = await client.get('/api/schedule', params={'group': 'НТ-24-01', 'event': 'refresh'}, headers={'If-None-Match': first.headers['etag']})
                self.assertEqual(second.status_code, 304)
                self.assertEqual(second.content, b'')
                self.assertIn('X-Source-Checked-At', second.headers)
                for path in ('/api/admin/analytics/daily', '/api/admin/analytics/details', '/api/admin/server'):
                    self.assertEqual((await client.get(path)).status_code, 401)

    async def test_teacher_failure_preserves_last_good(self):
        service = TeacherHintsService()
        await service.load()
        before = service.teachers.copy()
        with patch('teacher_hints.fetch_teachers_sync', side_effect=ValueError('invalid')):
            self.assertFalse(await service.refresh())
        self.assertEqual(service.teachers, before)

    async def test_admin_refresh_retains_auth_csrf_and_same_origin(self):
        import main
        import admin_auth
        await admin_auth.init_admin_db()
        service = ScheduleService()
        await service.load()
        service.install(snapshot(), time.time())
        token = await admin_auth.create_session(next(iter(admin_auth.ADMIN_IDS)), 'Test', '', '127.0.0.1', 'synthetic')
        with patch.object(main.app.state, 'schedule', service), patch('schedule_service.fetch_schedule_sync', return_value=snapshot()):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='https://localhost') as client:
                client.cookies.set(admin_auth.COOKIE_NAME, token)
                me = await client.get('/api/admin/me')
                self.assertEqual(me.status_code, 200)
                csrf = me.json()['data']['csrf']
                without = await client.post('/api/admin/actions/refresh-schedule', json={}, headers={'Origin': 'https://localhost'})
                self.assertEqual(without.status_code, 403)
                foreign = await client.post('/api/admin/actions/refresh-schedule', json={}, headers={'Origin': 'https://foreign.invalid', 'X-CSRF-Token': csrf})
                self.assertEqual(foreign.status_code, 403)
                refreshed = await client.post('/api/admin/actions/refresh-schedule', json={}, headers={'Origin': 'https://localhost', 'X-CSRF-Token': csrf})
                self.assertEqual(refreshed.status_code, 200)
                self.assertTrue(refreshed.json()['data']['refreshed'])
                for path in ('/api/admin/analytics/daily', '/api/admin/analytics/details'):
                    result = await client.get(path)
                    self.assertEqual(result.status_code, 200)
                    self.assertNotIn('uid', json.dumps(result.json()))

    async def test_admin_rollback_requires_session_csrf_and_same_origin(self):
        import main
        import admin_auth
        await admin_auth.init_admin_db()
        service = ScheduleService()
        await service.load()
        original = snapshot()
        newer = copy.deepcopy(original)
        newer[next(iter(newer))]['понеділок'][0]['subject'] = 'Оновлена математика'
        service.install(newer, time.time())
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('INSERT INTO schedule_snapshot VALUES (1, ?, ?)', (json.dumps(newer), time.time()))
            db.execute('INSERT INTO schedule_snapshot_previous VALUES (1, ?, ?)', (json.dumps(original), time.time()-60))
        token = await admin_auth.create_session(next(iter(admin_auth.ADMIN_IDS)), 'Test', '', '127.0.0.1', 'synthetic')
        with patch.object(main.app.state, 'schedule', service):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url='https://localhost') as client:
                path = '/api/admin/actions/rollback-schedule'
                self.assertEqual((await client.post(path, json={}, headers={'Origin':'https://localhost'})).status_code, 401)
                client.cookies.set(admin_auth.COOKIE_NAME, token)
                csrf = (await client.get('/api/admin/me')).json()['data']['csrf']
                self.assertEqual((await client.post(path, json={}, headers={'Origin':'https://localhost'})).status_code, 403)
                self.assertEqual((await client.post(path, json={}, headers={'Origin':'https://foreign.invalid','X-CSRF-Token':csrf})).status_code, 403)
                result = await client.post(path, json={}, headers={'Origin':'https://localhost','X-CSRF-Token':csrf})
                self.assertEqual(result.status_code, 200)
                self.assertEqual(service.raw, original)
                self.assertTrue(service.metadata()['stale'])


if __name__ == '__main__':
    unittest.main()
