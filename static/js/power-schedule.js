const PowerSchedule = (() => {
    const dialog = document.getElementById('power-schedule');
    const trigger = document.getElementById('power-schedule-open');
    const message = document.getElementById('power-schedule-status');
    const daysContainer = document.getElementById('power-schedule-days');
    const formatter = new Intl.DateTimeFormat('uk-UA', { timeZone: 'Europe/Kyiv', hour: '2-digit', minute: '2-digit' });
    const bolt = '<svg aria-hidden="true" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m13 2-9 12h7l-1 8 10-12h-7l1-8Z"/></svg>';
    const refreshMilliseconds = 30000;
    let active = false;
    let timer;
    let pending = false;
    let snapshot;
    let failed = false;
    let selectedDate;
    let dialogSignature;

    function formatMinute(minute) {
        return [Math.floor(minute / 60), minute % 60].map(value => String(value).padStart(2, '0')).join(':');
    }

    function dates() {
        const today = getKyivNow();
        const tomorrow = new Date(today);
        tomorrow.setDate(tomorrow.getDate() + 1);
        return [dateKey(today), dateKey(tomorrow)];
    }

    function intervals(day) {
        const value = snapshot?.days?.[day];
        if (!Array.isArray(value)) return null;
        return value.every(slot => Array.isArray(slot) && slot.length === 2 &&
            slot.every(Number.isInteger) && slot[0] >= 0 && slot[0] < slot[1] && slot[1] <= 1440) ? value : null;
    }

    function stale() {
        const checked = Date.parse(snapshot?.checked_at);
        return failed || !navigator.onLine || snapshot?.stale || !Number.isFinite(checked) ||
            Date.now() - checked > 180000;
    }

    function lessonBounds(time) {
        const match = /^(\d{1,2}):([0-5]\d)\s*[-–]\s*(\d{1,2}):([0-5]\d)$/.exec(time);
        if (!match || Number(match[1]) > 23 || Number(match[3]) > 23) return null;
        const start = Number(match[1]) * 60 + Number(match[2]);
        const end = Number(match[3]) * 60 + Number(match[4]);
        return start < end ? [start, end] : null;
    }

    function renderCards(day = selectedDate) {
        selectedDate = day;
        const slots = !stale() && dates().includes(day) ? intervals(day) : null;
        for (const card of document.querySelectorAll('#dynamic-schedule-list .lesson-card')) {
            const bounds = slots?.length ? lessonBounds(card.dataset.lessonTime) : null;
            const overlaps = bounds ? slots.map(([from, to]) => [Math.max(from, bounds[0]), Math.min(to, bounds[1])])
                .filter(([from, to]) => from < to) : [];
            const key = JSON.stringify(overlaps);
            if (card.dataset.outageKey === key) continue;
            card.dataset.outageKey = key;
            card.querySelector('.outage-status')?.remove();
            if (!overlaps.length) continue;
            const [start, end] = bounds;
            const [[from, to]] = overlaps;
            const ranges = overlaps.map(([a, b]) => formatMinute(a) + '–' + formatMinute(b)).join(', ');
            let label = 'Без світла ' + ranges;
            if (overlaps.length === 1 && from === start) label = to === end ? 'Вся пара без світла' : 'Без світла до ' + formatMinute(to);
            else if (overlaps.length === 1 && to === end) label = 'Без світла з ' + formatMinute(from);

            const status = document.createElement('div');
            status.className = 'outage-status';
            status.innerHTML = '<div class="outage-label">' + bolt + '<span></span></div><div class="outage-track" aria-hidden="true"></div>';
            status.querySelector('.outage-label span').textContent = label;
            const track = status.querySelector('.outage-track');
            for (const [a, b] of overlaps) {
                const segment = document.createElement('span');
                segment.style.insetInlineStart = (a - start) * 100 / (end - start) + '%';
                segment.style.inlineSize = (b - a) * 100 / (end - start) + '%';
                track.append(segment);
            }
            card.append(status);
        }
    }

    function renderDialog() {
        if (!dialog.open) return;
        const [today, tomorrow] = dates();
        const rows = [intervals(today), intervals(tomorrow)];
        const checked = snapshot?.checked_at ? new Date(snapshot.checked_at) : null;
        const unavailable = failed || !navigator.onLine || Boolean(snapshot && stale());
        const checkedLabel = checked && Number.isFinite(checked.getTime()) ? formatter.format(checked) : '';
        const status = unavailable ? (checkedLabel ? 'Дані могли змінитися. Остання перевірка о ' + checkedLabel :
            'Графік тимчасово недоступний') : checkedLabel ? 'Перевірено о ' + checkedLabel : 'Завантажуємо графік…';
        if (message.textContent !== status) message.textContent = status;
        const signature = JSON.stringify([rows, today, tomorrow, unavailable, checkedLabel !== '']);
        if (signature === dialogSignature) return;
        dialogSignature = signature;
        daysContainer.replaceChildren();
        for (const [index, day] of [today, tomorrow].entries()) {
            const section = document.createElement('section');
            const title = document.createElement('h2');
            title.textContent = (index === 0 ? 'Сьогодні' : 'Завтра') + ' · ' + day.slice(8) + '.' + day.slice(5, 7);
            section.append(title);
            const slots = rows[index];
            if (slots?.length) {
                const list = document.createElement('ul');
                for (const [start, end] of slots) {
                    const row = document.createElement('li');
                    row.textContent = 'Без світла ' + formatMinute(start) + '–' + formatMinute(end);
                    list.append(row);
                }
                section.append(list);
            } else if (slots || checkedLabel || unavailable) {
                const description = document.createElement('p');
                description.textContent = slots ? 'За графіком вимкнень немає' :
                    unavailable ? 'Даних немає' : 'Графік ще не опубліковано';
                section.append(description);
            }
            daysContainer.append(section);
        }
    }

    function scheduleRefresh(immediate = false) {
        clearTimeout(timer);
        if (!active || document.hidden || !navigator.onLine) return;
        if (immediate) void refresh();
        else {
            // Spread recurring requests to MyKep after classes and app resumes.
            timer = setTimeout(refresh, refreshMilliseconds + Math.random() * 3000);
        }
    }

    async function refresh() {
        if (pending || !active || document.hidden || !navigator.onLine) return;
        pending = true;
        try {
            snapshot = await withRequestTimeout(5000, async signal => {
                const response = await fetch('/api/power-schedule', { cache: 'no-store', signal });
                if (!response.ok) throw new Error('Power schedule unavailable');
                return response.json();
            });
            failed = false;
        } catch {
            failed = true;
        } finally {
            pending = false;
            renderCards();
            renderDialog();
            scheduleRefresh();
        }
    }

    function resume() {
        renderCards();
        renderDialog();
        scheduleRefresh(true);
    }

    trigger.addEventListener('click', () => {
        dialog.showModal();
        renderDialog();
    });
    document.addEventListener('visibilitychange', resume);
    window.addEventListener('online', resume);
    window.addEventListener('offline', resume);
    window.addEventListener('pageshow', event => { if (event.persisted) resume(); });
    return {
        renderCards,
        setActive(value) {
            if (active === value) return;
            active = value;
            if (!active && dialog.open) dialog.close();
            if (active) resume();
            else clearTimeout(timer);
        },
    };
})();
