const assert = require('node:assert/strict');
const {chromium, webkit} = require('playwright');
const {startFixtureServer} = require('./fixture-server.cjs');

async function verify(browser, url) {
    const context = await browser.newContext({viewport:{width:320,height:658},hasTouch:true,serviceWorkers:'block'});
    try {
        const page = await context.newPage();
        await page.clock.install({time:new Date('2026-10-14T05:00:00Z')});
        await page.addInitScript(() => {
            localStorage.setItem('mykep_onboarded','true');
            localStorage.setItem('mykep_group','ПІ-24-02');
            sessionStorage.setItem('mykep_browser_session','yes');
        });

        const errors = [];
        page.on('pageerror', error => errors.push(error.message));
        const external = [];
        page.on('request', request => {
            if (new URL(request.url()).origin !== url) external.push(request.url());
        });
        let calls = 0;
        let days = {'2026-10-14':[[470,510]],'2026-10-15':null};
        let stale = false;
        await page.route('**/api/power-schedule', route => {
            calls++;
            return route.fulfill({json:{days, stale, checked_at:'2026-10-14T05:00:00Z'}});
        });

        await page.goto(url + '/schedule.html');
        await page.getByText('Без світла до 08:30').first().waitFor();
        const cards = page.locator('.lesson-card');
        assert.equal(await cards.nth(2).locator('.outage-status').count(),0);
        assert.equal(await cards.first().locator('.outage-track span').evaluate(el => el.style.inlineSize),'50%');

        assert.equal(await page.getByRole('button',{name:'Світло',exact:true}).count(),0);
        assert.equal(await page.locator('#power-schedule').count(),0);
        const today = page.locator('.day-item[data-date="2026-10-14"]');
        const tomorrow = page.locator('.day-item[data-date="2026-10-15"]');
        await tomorrow.click();
        assert.equal(await page.locator('.outage-status').count(),0);

        days = {'2026-10-14':[[530,550]],'2026-10-15':[[480,540]]};
        await page.clock.runFor(34000);
        await cards.first().getByText('Вся пара без світла').waitFor();
        await today.click();
        await cards.first().getByText('Без світла з 08:50').waitFor();
        await page.selectOption('#schedule-week','1');
        await page.waitForFunction(() => !document.querySelector('.day-item[data-date]:not([data-date=""])'));
        assert.equal(await page.locator('.outage-status').count(),0);

        await page.selectOption('#schedule-week','auto');
        await today.click();
        const updatedBadge = cards.first().getByText('Без світла з 08:50');
        await updatedBadge.waitFor();
        stale = true;
        await page.clock.runFor(34000);
        await updatedBadge.waitFor({state:'detached'});
        await page.evaluate(() => Tabs.show('dashboard', {immediate:true}));
        const before = calls;
        await page.clock.runFor(70000);
        assert.equal(calls,before);
        assert.deepEqual(external,[]);
        assert.deepEqual(errors,[]);
    } finally {
        await context.close();
    }
}

async function run() {
    const server = await startFixtureServer();
    try {
        for (const engine of [chromium, webkit]) {
            const channel = engine === chromium ? process.env.PLAYWRIGHT_BROWSER_CHANNEL : undefined;
            const browser = await engine.launch({channel});
            try { await verify(browser, server.url); }
            finally { await browser.close(); }
        }
        console.log('Power schedule verified in Chromium and WebKit');
    } finally {
        await server.close();
    }
}

run().catch(error => { console.error(error); process.exitCode = 1; });
