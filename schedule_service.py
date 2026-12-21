"""Schedule parsing, persistent last-good snapshot and single-flight refresh."""
import asyncio
from collections import OrderedDict
import json
import hashlib
import logging
import re
import time
from datetime import datetime, timedelta, date
from typing import Dict, Any, Optional

from config import BASE_DIR, KYIV, REFRESH_SECONDS, RETRY_SECONDS
from database import connect
from upstream import fetch_college

logger = logging.getLogger(__name__)
URL = "https://kep.nung.edu.ua/pages/education/schedule"
BELLS = json.loads((BASE_DIR / 'static/data/bells.json').read_text(encoding='utf-8'))
CALENDAR_CONFIG = json.loads((BASE_DIR / 'static/data/calendar.json').read_text(encoding='utf-8'))
CYCLE_START = date.fromisoformat(CALENDAR_CONFIG['cycle_start'])
if CYCLE_START.weekday() != 0 or CALENDAR_CONFIG['cycle_weeks'] != 4:
    raise ValueError('Calendar requires a Monday anchor and a four-week cycle')
# College calendar: kep.nung.edu.ua/pages/education/distribution_of_weeks
TERMS = [(date.fromisoformat(term['start']), date.fromisoformat(term['end'])) for term in CALENDAR_CONFIG['terms']]


def teaching_term(day):
    return next((term for term in TERMS if term[0] <= day <= term[1]), None)


MIN_SCHEDULE_DATE, MAX_SCHEDULE_DATE = date(2000, 1, 1), date(2100, 12, 25)


def build_bell_times(duration1, duration2):
    first, second = (str(80 if int(value) == 80 else 60) for value in (duration1, duration2))
    def minutes(value):
        hour, minute = map(int, value.split(':'))
        return hour * 60 + minute
    offset = minutes(BELLS[first][4][0]) - minutes(BELLS[second][4][0])
    def shifted(value):
        total = minutes(value) + offset
        return f'{total // 60:02d}:{total % 60:02d}'
    return BELLS[first][:4] + [[shifted(value) for value in slot] for slot in BELLS[second][4:]]


def normalize_group(value):
    return re.sub(r"[\s\-\N{EN DASH}-]", "", str(value)).casefold()


def split_groups(value):
    return [g.strip() for g in re.split(r"[/,|]", str(value)) if g.strip()]


def fetch_schedule_sync():
    import chompjs
    source = fetch_college(URL, 8_000_000)
    match = re.search(r"normalizeScheduleGroups\s*\(\s*\{", source)
    if not match:
        raise ValueError('Schedule data not found in source')
    data = chompjs.parse_js_object(source[match.end() - 1:])
    validate_snapshot(data)
    return data


DAYS = ('понеділок', 'вівторок', 'середа', 'четвер', "п'ятниця", 'субота')


def day_key(value: str) -> str:
    return value.strip().lower().replace('’', "'").replace('ʼ', "'")


def parse_condition(value: str) -> tuple[frozenset[int], Optional[date]]:
    """The date is metadata, never part of the cycle-week list."""
    if not isinstance(value, str):
        raise ValueError('Week condition must be text')
    text = value.lower().strip().replace('–', '-').replace('\u2014', '-').replace('−', '-')
    start = None
    match = re.search(r'\s*\(\s*(?:з|від)\s+(\d{2}\.\d{2}\.\d{4})\s*\)\s*$', text)
    if match:
        start = datetime.strptime(match[1], '%d.%m.%Y').date()
        text = text[:match.start()].strip()
    if text in ('', 'всі', 'усі', 'всі тижні', 'усі тижні', 'щотижня'):
        return frozenset((1, 2, 3, 4)), start
    text = re.sub(r'\s+(?:та|і)\s+', ',', text)
    text = re.sub(r'[/\\;.]+', ',', text)
    if not re.fullmatch(r'[1-4]\s*(?:-\s*[1-4])?(?:\s*,\s*[1-4]\s*(?:-\s*[1-4])?)*', text):
        raise ValueError('Unrecognized week condition')
    weeks = set()
    for part in text.split(','):
        bounds = [int(n.strip()) for n in part.split('-')]
        if len(bounds) == 2:
            if bounds[0] > bounds[1]:
                raise ValueError('Reversed week range')
            weeks.update(range(bounds[0], bounds[1] + 1))
        else:
            weeks.add(bounds[0])
    return frozenset(weeks), start


def snapshot_counts(data: dict) -> dict:
    return {'groups': len(data), 'lessons': sum(len(ls) for days in data.values() for ls in days.values())}


def validate_snapshot(data: dict) -> None:
    if not isinstance(data, dict) or not data:
        raise ValueError('Empty or invalid snapshot')
    for group, days in data.items():
        if not isinstance(group, str) or not group.strip() or not isinstance(days, dict) or not days:
            raise ValueError('Invalid group or days')
        normalized_days = set()
        for day, lessons in days.items():
            if not isinstance(day, str) or day_key(day) not in DAYS or day_key(day) in normalized_days:
                raise ValueError('Invalid or duplicate day')
            normalized_days.add(day_key(day))
            if not isinstance(lessons, list):
                raise ValueError('Invalid lesson list')
            for lesson in lessons:
                if not isinstance(lesson, dict):
                    raise ValueError('Invalid lesson')
                number = lesson.get('number')
                if isinstance(number, bool) or str(number) not in tuple(map(str, range(1, 9))):
                    raise ValueError('Invalid lesson number')
                for field in ('subject', 'teacher', 'cabinet'):
                    if not isinstance(lesson.get(field), str):
                        raise ValueError('Missing lesson field')
                if not lesson['subject'].strip():
                    raise ValueError('Empty subject')
                for field in ('subgroup', 'condition'):
                    if field in lesson and not isinstance(lesson[field], str):
                        raise ValueError('Invalid lesson context')
                parse_condition(lesson.get('week', lesson.get('weeks', '')))
                if 'week' in lesson and 'weeks' in lesson and lesson['week'] != lesson['weeks']:
                    raise ValueError('Conflicting week conditions')
        if not set(DAYS[:5]).issubset(normalized_days):
            raise ValueError('Missing weekday; an empty day must be explicit')


def valid_snapshot(data):
    try:
        validate_snapshot(data)
        return True
    except (ValueError, TypeError):
        return False


class PendingSnapshot(ValueError):
    """A structurally complete reduction still needs an independent fetch."""


class ScheduleService:
    def __init__(self):
        self.raw = {}
        self.groups = []
        self.updated_at = 0.0
        self.last_attempt = 0.0
        self.last_error = False
        self.lock = asyncio.Lock()
        self.task = None
        self._group_names = {}
        self._group_blocks = {}
        self._built = OrderedDict()
        self._responses = OrderedDict()
        # Diagnostics for the admin panel (never exposed publicly).
        self.last_attempt_wall = 0.0
        self.last_error_type = None
        self.last_error_reason = None
        self.last_duration_ms = None
        self.refresh_ok = 0
        self.refresh_failed = 0
        self.counts = {}
        self.previous_counts = {}
        self.pending_fingerprint = None
        self.pending_since = None
        self.rollback_available = False

    def check_replacement(self, data: dict) -> None:
        if not self.raw:
            return
        previous_days = {normalize_group(group): {day_key(day) for day in days}
                         for key, days in self.raw.items() for group in split_groups(key)}
        for key, days in data.items():
            for group in split_groups(key):
                if previous_days.get(normalize_group(group), set()) - {day_key(day) for day in days}:
                    raise ValueError('Previously present day is missing; use an explicit empty list')
        counts = snapshot_counts(data)
        shrinking = any(counts[key] < self.counts[key] * ratio
                        for key, ratio in (('groups', .8), ('lessons', .65)))
        if not shrinking:
            self.pending_fingerprint = self.pending_since = None
            return
        fingerprint = hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        now = time.monotonic()
        if fingerprint != self.pending_fingerprint:
            self.pending_fingerprint, self.pending_since = fingerprint, now
            raise PendingSnapshot('Suspicious schedule decrease; awaiting another independent fetch')
        if now - self.pending_since < RETRY_SECONDS:
            raise PendingSnapshot('Suspicious schedule decrease; confirmation is too early')

    def install(self, data, updated_at):
        validate_snapshot(data)
        self.previous_counts = self.counts
        self.counts = snapshot_counts(data)
        if self.previous_counts and any(self.counts[k] < self.previous_counts[k] for k in self.counts):
            logger.warning('Schedule size decreased: %s -> %s; inspect semester/source changes', self.previous_counts, self.counts)
        self.raw = data
        self.groups = sorted({g for key in data for g in split_groups(key)})
        self._group_names = {}
        self._group_blocks = {}
        for group in self.groups:
            self._group_names.setdefault(normalize_group(group), group)
        for key, block in data.items():
            for group in split_groups(key):
                self._group_blocks.setdefault(normalize_group(group), {})[key] = block
        self.updated_at = updated_at
        self._built.clear()
        self._responses.clear()

    async def load(self):
        async with connect() as db:
            await db.execute("CREATE TABLE IF NOT EXISTS schedule_snapshot (id INTEGER PRIMARY KEY CHECK (id=1), data TEXT NOT NULL, updated_at REAL NOT NULL)")
            await db.execute("CREATE TABLE IF NOT EXISTS schedule_snapshot_previous (id INTEGER PRIMARY KEY CHECK (id=1), data TEXT NOT NULL, updated_at REAL NOT NULL)")
            await db.commit()
            rows = await db.execute_fetchall("SELECT data, updated_at, 0 FROM schedule_snapshot WHERE id=1 UNION ALL SELECT data, updated_at, 1 FROM schedule_snapshot_previous WHERE id=1")
        for row in rows:
            try:
                data = json.loads(row[0])
                if valid_snapshot(data):
                    self.install(data, row[1])
                    if row[2]:
                        self.last_error = True
                        self.last_error_type = 'SnapshotRecovery'
                        self.last_error_reason = 'Recovered previous valid snapshot'
                    break
            except (ValueError, TypeError):
                logger.warning("Invalid saved snapshot, will refresh")
        for row in rows:
            if row[2]:
                try:
                    previous = json.loads(row[0])
                    self.rollback_available = valid_snapshot(previous) and previous != self.raw
                except (ValueError, TypeError):
                    logger.warning('Invalid previous snapshot; manual rollback unavailable')

    async def refresh(self):
        async with self.lock:
            # Also suppress sequential retries from a cold-cache request burst.
            if self.last_attempt and time.monotonic() - self.last_attempt < RETRY_SECONDS:
                return False
            self.last_attempt = time.monotonic()
            self.last_attempt_wall = time.time()
            started = time.monotonic()
            try:
                data = await asyncio.to_thread(fetch_schedule_sync)
                validate_snapshot(data)
                self.check_replacement(data)
                updated_at = time.time()
                changed = bool(self.raw and self.raw != data)
                async with connect() as db:
                    await db.execute('BEGIN IMMEDIATE')
                    if changed:
                        await db.execute("INSERT OR REPLACE INTO schedule_snapshot_previous VALUES (1, ?, ?)", (json.dumps(self.raw, ensure_ascii=False), self.updated_at))
                    await db.execute("INSERT OR REPLACE INTO schedule_snapshot VALUES (1, ?, ?)", (json.dumps(data, ensure_ascii=False), updated_at))
                    await db.commit()
                self.install(data, updated_at)
                self.rollback_available = self.rollback_available or changed
                self.last_error = False
                self.last_error_type = None
                self.last_error_reason = None
                self.pending_fingerprint = self.pending_since = None
                self.refresh_ok += 1
                self.last_duration_ms = round((time.monotonic() - started) * 1000)
                logger.info("Refreshed schedule: %s groups", len(self.groups))
                return True
            except Exception as exc:
                if not isinstance(exc, PendingSnapshot):
                    self.pending_fingerprint = self.pending_since = None
                self.last_error = True
                self.last_error_type = type(exc).__name__
                self.last_error_reason = str(exc)[:160] if isinstance(exc, ValueError) else None
                self.refresh_failed += 1
                self.last_duration_ms = round((time.monotonic() - started) * 1000)
                logger.warning("Schedule refresh failed (%s); retaining cached data", type(exc).__name__)
                return False

    async def rollback(self) -> None:
        async with self.lock:
            async with connect() as db:
                await db.execute('BEGIN IMMEDIATE')
                rows = await db.execute_fetchall('SELECT data, updated_at FROM schedule_snapshot_previous WHERE id=1')
                if not rows:
                    raise ValueError('No previous schedule snapshot')
                data = json.loads(rows[0][0])
                validate_snapshot(data)
                if data == self.raw:
                    raise ValueError('Previous snapshot matches the current schedule')
                if self.raw:
                    await db.execute('INSERT OR REPLACE INTO schedule_snapshot_previous VALUES (1, ?, ?)', (json.dumps(self.raw, ensure_ascii=False), self.updated_at))
                await db.execute('INSERT OR REPLACE INTO schedule_snapshot VALUES (1, ?, ?)', rows[0])
                await db.commit()
            self.install(data, rows[0][1])
            self.rollback_available = True
            self.last_error = True
            self.last_error_type = 'ManualRollback'
            self.last_error_reason = 'Previous snapshot restored; awaiting source revalidation'
            self.last_attempt = time.monotonic()
            self.pending_fingerprint = self.pending_since = None

    async def run(self):
        while True:
            await self.refresh()
            await asyncio.sleep(RETRY_SECONDS if self.last_error else REFRESH_SECONDS)

    def metadata(self):
        return {"updated_at": datetime.fromtimestamp(self.updated_at, KYIV).isoformat() if self.updated_at else None,
                "stale": bool(self.raw) and (self.last_error or time.time() - self.updated_at > REFRESH_SECONDS * 2)}

    def diagnostics(self):
        now = time.time()
        next_in = None
        if self.last_attempt:
            wait = RETRY_SECONDS if self.last_error else REFRESH_SECONDS
            next_in = max(0, round(wait - (time.monotonic() - self.last_attempt)))
        return {
            **self.metadata(),
            "ready": bool(self.raw),
            "counts": self.counts,
            "previous_counts": self.previous_counts,
            "pending_confirmation": self.pending_fingerprint is not None,
            "rollback_available": self.rollback_available,
            "groups": len(self.groups),
            "age_seconds": round(now - self.updated_at) if self.updated_at else None,
            "last_attempt": datetime.fromtimestamp(self.last_attempt_wall, KYIV).isoformat() if self.last_attempt_wall else None,
            "last_error": self.last_error,
            "last_error_type": self.last_error_type,
            "last_error_reason": self.last_error_reason,
            "last_duration_ms": self.last_duration_ms,
            "refresh_ok": self.refresh_ok,
            "refresh_failed": self.refresh_failed,
            "refresh_interval": REFRESH_SECONDS,
            "retry_interval": RETRY_SECONDS,
            "next_refresh_in": next_in,
            "retry_blocked_for": max(0, round(RETRY_SECONDS - (time.monotonic() - self.last_attempt))) if self.last_attempt else 0,
        }

    def canonical_group(self, group):
        return self._group_names.get(normalize_group(group))

    def build(self, group, duration1, duration2, week=None, monday=None, ignore_start=False, now=None):
        now = now or datetime.now(KYIV)
        name = normalize_group(group)
        key = (name, duration1, duration2, week, monday, ignore_start, now.date())
        if key in self._built:
            self._built.move_to_end(key)
            return self._built[key]
        checked_on = datetime.fromtimestamp(self.updated_at, KYIV).date() if self.updated_at else None
        result = build_group_schedule(self._group_blocks.get(name), group, duration1, duration2,
                                      week=week, monday=monday, ignore_start=ignore_start,
                                      checked_on=checked_on, now=now)
        if result is not None:
            if len(self._built) >= 1024:
                self._built.popitem(last=False)
            self._built[key] = result
        return result

    def schedule_response(self, group, duration1, duration2, week, monday, meta, now):
        current = self.build(group, duration1, duration2, now=now)
        calendar = calendar_metadata(now, current)
        # The default week rolls over after Saturday's last lesson, before midnight.
        key = (group, duration1, duration2, week, monday, now.date(), calendar['default_monday'],
               meta['updated_at'], meta['stale'])
        if key in self._responses:
            self._responses.move_to_end(key)
            return self._responses[key]

        data = current if week is None and monday is None else self.build(
            group, duration1, duration2, week=week, monday=monday, now=now)
        cycle = {str(w): self.build(group, duration1, duration2, week=w, ignore_start=True, now=now)
                 for w in range(1, 5)}
        content = json.dumps([data, cycle, calendar], sort_keys=True, ensure_ascii=False).encode()
        tag = '"' + hashlib.sha256(content).hexdigest() + '"'
        body = json.dumps({'status': 'success', 'data': data, 'cycle': cycle, 'calendar': calendar, 'meta': meta},
                          ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
        if len(self._responses) >= 128:
            self._responses.popitem(last=False)
        self._responses[key] = (tag, body)
        return tag, body


def get_academic_week(target_date: date) -> int:
    term = teaching_term(target_date)
    base_monday = term[0] - timedelta(days=term[0].weekday()) if term else CYCLE_START
    delta_days = (target_date - base_monday).days
    if delta_days < 0:
        return 1
    return (delta_days // 7 % CALENDAR_CONFIG['cycle_weeks']) + 1

def is_lesson_active(weeks_str: str, current_week: int, lesson_date: Optional[date] = None) -> bool:
    weeks, start = parse_condition(weeks_str)
    if start and lesson_date is None:
        raise ValueError('A dated condition needs a concrete lesson date')
    return current_week in weeks and (start is None or lesson_date >= start)


def subgroup_for(lesson: dict) -> Optional[dict]:
    explicit = lesson.get('subgroup')
    subject = lesson['subject']
    match = re.search(r'\(\s*(\d+)\s*(підгрупа|група)\s*\)', subject, re.I)
    if explicit:
        return {'context': subject.strip(), 'value': explicit, 'label': explicit}
    if not match:
        return None
    # A selection belongs to this subject and marker kind, never all subjects.
    context = (subject[:match.start()] + subject[match.end():]).strip() + '|' + match[2].lower()
    return {'context': context, 'value': match[1], 'label': f'{match[1]} {match[2]}'}


def build_group_schedule(raw_schedule_data: dict, group_name: str, duration1: int, duration2: int,
                         week: Optional[int] = None, monday: Optional[date] = None,
                         ignore_start: bool = False, now: Optional[datetime] = None,
                         checked_on: Optional[date] = None) -> Optional[Dict[str, Any]]:
    """Build schedule for a single group from the in-memory raw data. No network calls."""
    if week is not None and (type(week) is not int or week not in (1, 2, 3, 4)):
        raise ValueError("Week must be an integer from 1 to 4")
    if monday is not None and not MIN_SCHEDULE_DATE <= monday <= MAX_SCHEDULE_DATE:
        raise ValueError('Schedule date is out of range')
    if not raw_schedule_data:
        return None

    search_group = normalize_group(group_name)
    blocks = [block for key, block in raw_schedule_data.items()
              if any(search_group == normalize_group(group) for group in split_groups(key))]
    if not blocks:
        return None

    normalized_schedule = {day: [] for day in DAYS}
    for block in blocks:
        for name, lessons in block.items():
            normalized_schedule[day_key(name)].extend(lessons)
    now = now or datetime.now(KYIV)
    base_monday = monday or (now.date() - timedelta(days=now.weekday()))
    days_to_check = {day: base_monday + timedelta(days=i) for i, day in enumerate(DAYS)}

    time_mapping = {
        str(i + 1): ' - '.join(slot)
        for i, slot in enumerate(build_bell_times(duration1, duration2))
    }

    full_week_schedule = {}
    for day_name, day_date in days_to_check.items():
        # Explicit cycle weeks are undated templates. Only dated views need a
        # teaching day and a source snapshot checked in the relevant term.
        term = teaching_term(day_date)
        if week is None and (not term or (checked_on is not None and checked_on < term[0])):
            full_week_schedule[day_name] = []
            continue
        week_num = week if week is not None else get_academic_week(day_date)
        formatted_day = []

        seen = set()
        for lesson in normalized_schedule.get(day_name, []):
            identity = json.dumps(lesson, sort_keys=True, ensure_ascii=False)
            if identity in seen:
                continue
            seen.add(identity)
            week_val = lesson.get("week", lesson.get("weeks", ""))

            weeks, starts_on = parse_condition(week_val)
            if week_num not in weeks or (not ignore_start and starts_on and day_date < starts_on):
                continue

            num = str(lesson.get("number"))
            formatted_day.append({
                "lesson": int(num) if num.isdigit() else 0,
                "time": time_mapping.get(num, "00:00 - 00:00"),
                "subject": lesson.get("subject", ""),
                "teacher": lesson.get("teacher", ""),
                "room": lesson.get("cabinet", ""),
                "condition": week_val,
                "starts_on": starts_on.isoformat() if starts_on else None,
                "subgroup": subgroup_for(lesson)
            })

        formatted_day.sort(key=lambda x: x["lesson"])
        full_week_schedule[day_name] = formatted_day

    return full_week_schedule



def calendar_metadata(now: datetime, data: dict) -> dict:
    monday = now.date() - timedelta(days=now.weekday())
    saturday = data.get('субота', [])
    end = max((lesson['time'].split(' - ')[1] for lesson in saturday), default='00:00')
    upcoming = now.weekday() == 6 or (now.weekday() == 5 and now.strftime('%H:%M') >= end)
    return {'config': CALENDAR_CONFIG, 'today': now.date().isoformat(), 'current_monday': monday.isoformat(),
            'default_monday': (monday + timedelta(days=7 if upcoming else 0)).isoformat(),
            'current_cycle': get_academic_week(monday)}
