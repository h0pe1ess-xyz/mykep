"""One background reader for the college's hourly outage schedule."""
import asyncio
import json
import logging
import re
import time
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import requests

from config import KYIV

QUEUE = '5.2'
URL = f'https://be-svitlo.oe.if.ua/schedule-by-queue?queue={QUEUE}'
REFRESH_SECONDS = 120
MAX_RESPONSE_BYTES = 32_768
logger = logging.getLogger(__name__)

Intervals = tuple[tuple[int, int], ...]
Schedule = dict[date, Intervals]


def minute(value: object, *, end: bool = False) -> int:
    if end and value in ('00:00', '24:00'):
        return 1440
    if not isinstance(value, str) or not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]', value):
        raise ValueError('Invalid outage time')
    return int(value[:2]) * 60 + int(value[3:])


def normalize(payload: object) -> Schedule:
    if not isinstance(payload, list) or len(payload) > 7:
        raise ValueError('Invalid outage schedule')
    days: Schedule = {}
    for row in payload:
        if not isinstance(row, dict) or not isinstance(row.get('eventDate'), str):
            raise ValueError('Invalid outage date')
        day = datetime.strptime(row['eventDate'], '%d.%m.%Y').date()
        queues = row.get('queues')
        slots = queues.get(QUEUE) if isinstance(queues, dict) else None
        if not isinstance(slots, list) or len(slots) > 48 or day in days:
            raise ValueError('Invalid outage intervals')
        intervals = []
        for slot in slots:
            if not isinstance(slot, dict) or type(slot.get('status')) is not int or slot['status'] != 1:
                raise ValueError('Unknown outage interval status')
            start, end = minute(slot.get('from')), minute(slot.get('to'), end=True)
            if start >= end:
                raise ValueError('Invalid outage interval bounds')
            intervals.append((start, end))
        merged: list[tuple[int, int]] = []
        for start, end in sorted(intervals):
            if merged and start <= merged[-1][1]:
                previous_start, previous_end = merged[-1]
                merged[-1] = (previous_start, max(previous_end, end))
            else:
                merged.append((start, end))
        days[day] = tuple(merged)
    return days


class SourceThrottled(Exception):
    def __init__(self, retry_after: str):
        super().__init__('Outage provider requested a delay')
        self.delay = 0.0
        try:
            if retry_after.isascii() and retry_after.isdecimal() and len(retry_after) <= 10:
                self.delay = float(retry_after)
            else:
                self.delay = max(0, parsedate_to_datetime(retry_after).timestamp() - time.time())
        except (ValueError, OverflowError, OSError):
            pass


def fetch_schedule() -> Schedule:
    deadline = time.monotonic() + 12
    with requests.get(URL, timeout=(3, 5), stream=True, allow_redirects=False,
                      headers={'Accept': 'application/json', 'Accept-Encoding': 'identity'}) as response:
        if response.status_code in (429, 503):
            raise SourceThrottled(response.headers.get('Retry-After', ''))
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError('Unexpected outage provider response')
        if response.headers.get('Content-Encoding', 'identity').lower() != 'identity':
            raise ValueError('Unexpected outage response encoding')
        body = bytearray()
        # A trickle of bytes must not keep the reader waiting for a whole chunk.
        for chunk in response.iter_content(1):
            if time.monotonic() > deadline:
                raise TimeoutError('Outage download deadline exceeded')
            if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                raise ValueError('Outage response exceeds size limit')
            body.extend(chunk)
    return normalize(json.loads(body))


class PowerScheduleService:
    def __init__(self) -> None:
        self.days: Schedule = {}
        self.checked_at: datetime | None = None
        self.failed = False
        self.checked_monotonic = 0.0

    async def run(self) -> None:
        failures = 0
        while True:
            delay = REFRESH_SECONDS
            try:
                self.days = await asyncio.to_thread(fetch_schedule)
                self.checked_at = datetime.now(timezone.utc)
                self.checked_monotonic = time.monotonic()
                self.failed = False
                failures = 0
            except (requests.RequestException, SourceThrottled, ValueError, TimeoutError) as exc:
                self.failed = True
                failures = min(failures + 1, 3)
                delay = min(REFRESH_SECONDS * (2 ** failures), 900)
                if isinstance(exc, SourceThrottled):
                    delay = max(delay, exc.delay)
                logger.warning('Power schedule refresh failed (%s); retry in %.0f seconds', type(exc).__name__, delay)
            await asyncio.sleep(delay)

    def snapshot(self) -> dict:
        today = datetime.now(KYIV).date()
        stale = self.failed or time.monotonic() - self.checked_monotonic > REFRESH_SECONDS + 20
        return {
            'checked_at': self.checked_at.isoformat() if self.checked_at else None,
            'stale': stale,
            'days': {day.isoformat(): self.days.get(day) for day in (today, today + timedelta(days=1))},
        }
