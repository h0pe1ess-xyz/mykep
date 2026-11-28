import asyncio
import logging
import time
import hashlib
import json
from datetime import datetime, date
from contextlib import asynccontextmanager
from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.body_limit import RequestBodyLimitMiddleware

from config import ADMIN_COOKIE_SECURE, BASE_DIR, PUBLIC_CSP, TELEGRAM_BOT_TOKEN, KYIV
from database import init_database
from schedule_service import ScheduleService, calendar_metadata, MIN_SCHEDULE_DATE, MAX_SCHEDULE_DATE, normalize_group
from activity_limits import ActivityLimits
from teacher_hints import TeacherHintsService
from power_schedule import PowerScheduleService
import admin_api
import admin_auth
import analytics
import server_metrics

logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(name)s: %(message)s')
# Never log Telegram request URLs, which contain the bot token.
logging.getLogger('httpx').setLevel(logging.WARNING)
logging.getLogger('httpcore').setLevel(logging.WARNING)
logger = logging.getLogger(__name__)
schedule = ScheduleService()
teachers = TeacherHintsService()
power_schedule = PowerScheduleService()
activity_limits = ActivityLimits()
usage_limits = ActivityLimits(client_burst=12, global_burst=120, global_rate=60,
                              daily_limit=50000, client_daily_limit=500, max_clients=10000)

ADMIN_DIR = BASE_DIR / 'admin_static'


async def _admin_housekeeping():
    while True:
        try:
            await admin_auth.cleanup()
        except Exception as exc:
            logger.warning('Admin cleanup failed (%s)', type(exc).__name__)
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(app):
    await init_database()
    await analytics.init_analytics_db()
    await admin_auth.init_admin_db()
    if not ADMIN_COOKIE_SECURE:
        logger.warning('ADMIN_COOKIE_SECURE=0: admin cookie without Secure flag (local testing only).')
    if not TELEGRAM_BOT_TOKEN:
        logger.warning('TELEGRAM_BOT_TOKEN is not set: Telegram login to /admin is unavailable.')
    tasks = []
    try:
        await analytics.start_writer()
        server_metrics.start_background()
        tasks.append(asyncio.create_task(_admin_housekeeping(), name='admin-housekeeping'))
        await schedule.load()
        await teachers.load()
        tasks.append(asyncio.create_task(teachers.run(), name='teacher-refresh'))
        tasks.append(asyncio.create_task(power_schedule.run(), name='power-schedule-refresh'))
        # Start serving immediately from last good data. A cold start returns 503
        # promptly rather than starting one upstream request for every visitor.
        tasks.append(asyncio.create_task(schedule.run(), name='schedule-refresh'))
        yield
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await server_metrics.stop_background()
        await analytics.stop_writer()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(RequestBodyLimitMiddleware, max_body_size=4096)
app.state.schedule = schedule
app.include_router(admin_api.router)


@app.exception_handler(admin_api.AdminError)
async def admin_error_handler(request: Request, exc: admin_api.AdminError):
    return admin_api.error_response(exc)


# Strict policy for the admin panel: only same-origin scripts/styles, no inline
# code, no framing, Trusted Types enforced (blocks DOM-XSS sinks in Chromium).
ADMIN_CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
             "connect-src 'self'; manifest-src 'self'; worker-src 'self'; font-src 'self'; "
             "frame-ancestors 'none'; base-uri 'none'; form-action 'none'; "
             "require-trusted-types-for 'script'; trusted-types mykep-admin")
API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
# Cloudflare injects its analytics beacon at the edge. Allow only that script
# path (including its version suffix); inline scripts and eval remain blocked.
# Existing inline style attributes require 'unsafe-inline' for styles only.
PUBLIC_CSP_VALUE = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                    "script-src-elem 'self' https://static.cloudflareinsights.com/beacon.min.js "
                    "https://static.cloudflareinsights.com/beacon.min.js/; "
                    "img-src 'self' data:; connect-src 'self'; font-src 'self'; manifest-src 'self'; "
                    "worker-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; "
                    "form-action 'self'")


@app.middleware('http')
async def response_headers(request: Request, call_next):
    started = time.perf_counter()
    path = request.url.path
    try:
        response = await call_next(request)
    except Exception as exc:
        logger.error('Request failed (%s)', type(exc).__name__)
        response = JSONResponse(status_code=500, content={
            'status': 'error', 'message': 'Тимчасова помилка сервера. Спробуйте пізніше.'})
    server_metrics.record(path, response.status_code, (time.perf_counter() - started) * 1000)
    h = response.headers
    h['X-Content-Type-Options'] = 'nosniff'
    h['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    h['X-Frame-Options'] = 'DENY'
    h['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()'
    h['Cross-Origin-Opener-Policy'] = 'same-origin'
    if request.url.scheme == 'https':
        h['Strict-Transport-Security'] = 'max-age=15552000'
    is_admin = path == '/admin' or path.startswith('/admin/') or path.startswith('/api/admin')
    if path.startswith('/api/'):
        h['Cache-Control'] = 'no-store'
        h['X-Robots-Tag'] = 'noindex'
        h['Content-Security-Policy'] = API_CSP
    elif path in ('/sw.js', '/admin/sw.js'):
        h['Cache-Control'] = 'no-store'
    elif path.endswith(('.html', '.js', '.css', '.json', '.txt', '.xml', '.webmanifest')) or path in ('/', '/admin/'):
        h['Cache-Control'] = 'no-cache'
    if is_admin:
        h['X-Robots-Tag'] = 'noindex, nofollow'
        h['Cross-Origin-Resource-Policy'] = 'same-origin'
        h['Referrer-Policy'] = 'no-referrer'
        if not path.startswith('/api/'):
            h['Content-Security-Policy'] = ADMIN_CSP
    elif PUBLIC_CSP and not path.startswith('/api/'):
        h['Content-Security-Policy'] = PUBLIC_CSP_VALUE
    if path in ('/llms.txt', '/llms-full.txt', '/robots.txt', '/sitemap.xml'):
        h['X-Robots-Tag'] = 'noindex'
    return response


@app.get('/api/health')
async def health():
    # Public liveness probe: deliberately minimal (details are in /admin).
    ready = bool(schedule.raw)
    return JSONResponse(status_code=200 if ready else 503, content={
        'status': 'ok' if ready else 'warming_up',
        'schedule': schedule.metadata(),
    })


@app.get('/api/schedule')
async def get_schedule(request: Request,
                       group: str = Query('ПІ-24-02', min_length=2, max_length=64),
                       duration1: int = Query(60),
                       duration2: int = Query(60),
                       uid: Optional[str] = Query(None, max_length=128),
                       week: Optional[int] = Query(None, ge=1, le=4),
                       mode: Optional[str] = Query(None, max_length=16),
                       monday: Optional[date] = Query(None),
                       event: Optional[str] = Query(None, pattern='^(view|interaction|refresh)$')):
    if duration1 not in (60, 80) or duration2 not in (60, 80):
        return JSONResponse(status_code=422, content={'status': 'error', 'message': 'Тривалість має бути 60 або 80 хвилин.'})
    if monday is not None and not MIN_SCHEDULE_DATE <= monday <= MAX_SCHEDULE_DATE:
        return JSONResponse(status_code=422, content={'status': 'error', 'message': 'Дата має бути в межах 2000-2100 років.'})
    if not schedule.raw:
        return JSONResponse(status_code=503, headers={'Retry-After': '30'}, content={
            'status': 'error', 'message': 'Розклад тимчасово недоступний. Спробуйте за хвилину.'})
    if monday and (monday.weekday() != 0 or week is not None):
        return JSONResponse(status_code=422, content={'status': 'error', 'message': 'Вкажіть понеділок календарного тижня або цикл.'})
    data = schedule.build(group, duration1, duration2, week=week, monday=monday)
    if data is None:
        return JSONResponse(status_code=404, content={'status': 'error', 'message': 'Групу не знайдено. Перевірте назву в налаштуваннях.'})
    kind = event or 'legacy_request'
    canonical = next((g for g in schedule.groups if normalize_group(g) == normalize_group(group)), group)
    if activity_limits.check(uid or '', canonical, kind) == 'accepted':
        if not analytics.record_request(uid, canonical, '/api/schedule', request.headers.get('user-agent', ''), mode, kind):
            activity_limits.forget(uid or '', canonical, kind)
    cycle = {str(w): schedule.build(group, duration1, duration2, week=w, ignore_start=True) for w in range(1, 5)}
    current = schedule.build(group, duration1, duration2)
    calendar = calendar_metadata(datetime.now(KYIV), current)
    tag = '"' + hashlib.sha256(json.dumps([data, cycle, calendar], sort_keys=True, ensure_ascii=False).encode()).hexdigest() + '"'
    meta = schedule.metadata()
    headers = {'ETag': tag, 'X-Source-Checked-At': meta['updated_at'] or '', 'X-Source-Stale': str(meta['stale']).lower()}
    if request.headers.get('if-none-match') == tag:
        return Response(status_code=304, headers=headers)
    return JSONResponse({'status': 'success', 'data': data, 'cycle': cycle, 'calendar': calendar, 'meta': meta}, headers=headers)


@app.get('/api/power-schedule')
async def college_power_schedule():
    return power_schedule.snapshot()


@app.get('/api/teacher-hints')
async def teacher_directory():
    if not teachers.teachers:
        return JSONResponse(status_code=503, content={'status': 'error'})
    return {'teachers': teachers.teachers, 'updated_at': teachers.updated_at}


class ActivityEvent(BaseModel):
    model_config = ConfigDict(extra='forbid')
    uid: str = Field(min_length=8, max_length=128, pattern=r'^[A-Za-z0-9_-]+$')
    group: str = Field(min_length=2, max_length=64)
    mode: Literal['standalone', 'browser']
    event: Literal['view', 'interaction', 'share_photo']


@app.post('/api/activity', status_code=204)
async def record_activity(request: Request, event: ActivityEvent):
    # A small action receipt does not build/serialize four schedule cycles.
    # Keep the existing schedule endpoint for historical reporting semantics.
    origin = request.headers.get('origin')
    if origin and origin != str(request.base_url).rstrip('/'):
        return Response(status_code=403)
    if not schedule.groups:
        return Response(status_code=503, headers={'Retry-After': '30'})
    group = next((g for g in schedule.groups if normalize_group(g) == normalize_group(event.group)), None)
    if group is None:
        return Response(status_code=422)
    admission = activity_limits.check(event.uid, group, event.event)
    if admission == 'duplicate':
        return Response(status_code=204)
    if admission == 'limited':
        return Response(status_code=429, headers={'Retry-After': '60'})
    accepted = analytics.record_request(event.uid, group, '/api/schedule',
                                        request.headers.get('user-agent', ''), event.mode, event.event)
    if not accepted:
        activity_limits.forget(event.uid, group, event.event)
        return Response(status_code=503, headers={'Retry-After': '30'})
    return Response(status_code=204)


class UsageEvent(BaseModel):
    model_config = {'extra': 'forbid'}
    uid: str = Field(min_length=8, max_length=128, pattern=r'^[A-Za-z0-9_-]+$')
    duration1: Literal[60, 80]
    duration2: Literal[60, 80]
    swipe: Literal['native', 'baseline']
    page: Optional[Literal['dashboard', 'schedule', 'settings', 'bells']] = None


@app.post('/api/usage', status_code=204)
async def record_usage(request: Request):
    origin = request.headers.get('origin')
    if origin and origin != str(request.base_url).rstrip('/'):
        return Response(status_code=403)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 1024:
            return Response(status_code=413)
        body.extend(chunk)
    try:
        event = UsageEvent.model_validate_json(bytes(body))
    except ValidationError:
        return Response(status_code=422)
    kind = f'usage-page-{event.page}' if event.page else 'usage-state'
    admission = usage_limits.check(event.uid, '', kind)
    if admission == 'duplicate':
        # Preserve the newest settings even when the page opening is deduplicated.
        kind = 'usage-state'
        admission = usage_limits.check(event.uid, '', kind)
        event.page = None
    if admission == 'limited':
        return Response(status_code=429, headers={'Retry-After': '60'})
    if admission == 'duplicate':
        return Response(status_code=204)
    if not analytics.record_usage(event.uid, event.duration1, event.duration2, event.swipe, event.page):
        usage_limits.forget(event.uid, '', kind)
        return Response(status_code=503, headers={'Retry-After': '30'})
    return Response(status_code=204)


@app.get('/api/groups')
async def get_groups():
    if not schedule.groups:
        return JSONResponse(status_code=503, headers={'Retry-After': '30'}, content={
            'status': 'error', 'message': 'Список груп тимчасово недоступний.'})
    # Group pickers are not schedule views and must not inflate statistics.
    return {'status': 'success', 'data': schedule.groups, 'meta': schedule.metadata()}

# Explicit allowlist: no user input ever reaches the filesystem path.
ADMIN_FILES = {
    'admin.css': 'text/css; charset=utf-8',
    'admin.js': 'text/javascript; charset=utf-8',
    'charts.js': 'text/javascript; charset=utf-8',
    'sw.js': 'text/javascript; charset=utf-8',
    'manifest.webmanifest': 'application/manifest+json',
    'icon-192.png': 'image/png',
    'icon-512.png': 'image/png',
    'maskable-512.png': 'image/png',
    'apple-touch-icon.png': 'image/png',
}


@app.api_route('/admin', methods=['GET', 'HEAD'], include_in_schema=False)
async def admin_redirect():
    return RedirectResponse(url='/admin/', status_code=308)


@app.api_route('/admin/', methods=['GET', 'HEAD'], include_in_schema=False)
async def admin_index():
    return FileResponse(ADMIN_DIR / 'index.html', media_type='text/html; charset=utf-8')


@app.api_route('/admin/{name}', methods=['GET', 'HEAD'], include_in_schema=False)
async def admin_file(name: str):
    media_type = ADMIN_FILES.get(name)
    if media_type is None:
        return JSONResponse(status_code=404, content={'status': 'error', 'message': 'Not found'})
    return FileResponse(ADMIN_DIR / name, media_type=media_type)


@app.api_route('/index.html', methods=['GET', 'HEAD'], include_in_schema=False)
async def canonical_home(request: Request):
    # Preserve launch parameters; use a relative target independent of Host headers.
    target = '/' + ('?' + request.url.query if request.url.query else '')
    return RedirectResponse(url=target, status_code=308)


@app.api_route('/schedule.html', methods=['GET', 'HEAD'], include_in_schema=False)
@app.api_route('/settings.html', methods=['GET', 'HEAD'], include_in_schema=False)
async def app_tab():
    return FileResponse(BASE_DIR / 'static' / 'index.html', media_type='text/html; charset=utf-8')


app.mount('/', StaticFiles(directory=str(BASE_DIR / 'static'), html=True), name='static')

if __name__ == '__main__':
    import uvicorn
    import os
    uvicorn.run('main:app', host=os.getenv('MYKEP_HOST', '127.0.0.1'), port=int(os.getenv('MYKEP_PORT', '8000')), reload=False, access_log=False)
