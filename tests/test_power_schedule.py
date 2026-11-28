import asyncio
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from config import KYIV
from power_schedule import PowerScheduleService, SourceThrottled, normalize


def day(value, *intervals):
    return {
        'eventDate': value,
        'queues': {'5.2': [{'from': start, 'to': end, 'status': 1} for start, end in intervals]},
    }


class PowerScheduleTests(unittest.IsolatedAsyncioTestCase):
    def test_normalizes_intervals_and_distinguishes_no_outages_from_missing_day(self):
        self.assertEqual(normalize([
            day('28.11.2026', ('21:00', '00:00'), ('19:00', '22:00'), ('13:00', '14:30')),
            day('29.11.2026'),
        ]), {
            date(2026, 11, 28): ((780, 870), (1140, 1440)),
            date(2026, 11, 29): (),
        })
        self.assertEqual(normalize([]), {})
        with self.assertRaises(ValueError):
            normalize([day('28.11.2026', ('22:00', '06:00'))])
        with self.assertRaises(ValueError):
            normalize([{'eventDate': '28.11.2026', 'queues': {}}])

    async def test_one_cached_snapshot_and_backoff_without_read_requests(self):
        service = PowerScheduleService()
        today = datetime.now(KYIV).date()
        published = {today: ((480, 540),)}
        sleeper = AsyncMock(side_effect=[None, asyncio.CancelledError()])
        with patch('power_schedule.fetch_schedule', side_effect=[published, SourceThrottled('360')]) as fetch:
            with patch('power_schedule.asyncio.sleep', sleeper):
                with self.assertRaises(asyncio.CancelledError):
                    await service.run()
            for _ in range(20):
                snapshot = service.snapshot()
                self.assertEqual(snapshot['days'][today.isoformat()], published[today])
                self.assertIsNone(snapshot['days'][(today + timedelta(days=1)).isoformat()])
                self.assertTrue(snapshot['stale'])
                self.assertIsNotNone(snapshot['checked_at'])
            self.assertEqual(fetch.call_count, 2)
        self.assertEqual([call.args[0] for call in sleeper.await_args_list], [120, 360])

    def test_rolls_over_in_kyiv_and_never_serves_yesterdays_intervals(self):
        service = PowerScheduleService()
        service.days = {date(2026, 11, 28): ((480, 540),), date(2026, 11, 29): ()}
        with patch('power_schedule.datetime') as clock:
            now = datetime(2026, 11, 28, 22, 1, tzinfo=timezone.utc)
            clock.now.side_effect = lambda zone: now.astimezone(zone)
            self.assertEqual(service.snapshot()['days'], {'2026-11-29': (), '2026-11-30': None})
