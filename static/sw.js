const CACHE_NAME = 'mykep-cache-v2.11.2-dev.4';
const RELEASE_VERSION = '2.11.2-dev.4';
const APP_SHELL = [
    "/js/brand.js?v=2.11.2-dev.4",
    "/manifest-test.json",
    "/icons/test-192.png",
    "/icons/test-512.png",
    "/js/requests.js?v=2.11.2-dev.4",
    "/js/calendar-config.js?v=2.11.2-dev.4",
    "/js/motion.js?v=2.11.2-dev.4",
    "/js/bells.js?v=2.11.2-dev.4",
    "/data/bells.json?v=2.11.2-dev.4",
    "/js/dialogs.js?v=2.11.2-dev.4",
    "/",
    "/about.html",
    "/css/about.css?v=2.11.2-dev.4",
    "/css/app.css?v=2.11.2-dev.4",
    "/manifest.json",
    "/favicon.ico",
    "/data/teacher-hints.json?v=2.11.2-dev.4",
    "/js/api.js?v=2.11.2-dev.4",
    "/js/app.js?v=2.11.2-dev.4",
    "/js/boot.js?v=2.11.2-dev.4",
    "/js/dashboard.js?v=2.11.2-dev.4",
    "/js/onboarding.js?v=2.11.2-dev.4",
    "/js/pwa.js?v=2.11.2-dev.4",
    "/js/schedule-share.js?v=2.11.2-dev.4",
    "/js/schedule.js?v=2.11.2-dev.4",
    "/js/power-schedule.js?v=2.11.2-dev.4",
    "/js/settings.js?v=2.11.2-dev.4",
    "/js/support.js?v=2.11.2-dev.4",
    "/js/tabs.js?v=2.11.2-dev.4",
    "/js/teacher-hints.js?v=2.11.2-dev.4",
    "/js/utils.js?v=2.11.2-dev.4",
    "/icons/install-144.webp",
    "/icons/icon-192.png",
    "/icons/icon-512.png",
    "/icons/maskable-orange-512.png"
];
const SHELL_HASHES = {"/": "37644ef089ed83f857e4e3539c01a27806af93200e7cfa4d4976bfad4610fb47", "/about.html": "e05ee2b88a3121fb35e231ab9aea0e253b8973f7d67b8fb942092dedd4272e62", "/css/about.css?v=2.11.2-dev.4": "63f9cb041b1dbb44e5d1bbcd99a0ea7b067221aaf0fcc5f2620d3081d1b2548b", "/css/app.css?v=2.11.2-dev.4": "fdaf9e4acd8a17cad6bbebe404a2428d639f5a839e97f1b6e8d6774af96dac10", "/data/bells.json?v=2.11.2-dev.4": "e0077bddf3aa9777c690934eac5ece991ce6b8cd5674ed9bb5eab66f1080d82c", "/data/teacher-hints.json?v=2.11.2-dev.4": "62925f89ce7b723ca830be198a8016d44f7c3c477ba9500ef3d201abe9555452", "/favicon.ico": "3fec7714d2adfa4acaadea48e6f7514939ad689ed026dd221aa58cd2d369d67b", "/icons/icon-192.png": "e470d3f6cf6976a2d12c35dfe249f0561ae0ad457f046bd3612a40568dc134bd", "/icons/icon-512.png": "e2d86fe6dd7d2571e5bd941129fc3aa88469cead4c53d381abcd33ffd514d40d", "/icons/install-144.webp": "e55475df6ab9a48853cc92e9a3059734d84f002c895fc0e704df8e906b595679", "/icons/maskable-orange-512.png": "4fc555360c7c3d0b0ff993540d30e599756a15a26418280dc583ebac28db8d86", "/icons/test-192.png": "ce18a52ebbd7e14bc09a1b3022abfd2e3f59d367dd7a96c14d00caf1de330ad9", "/icons/test-512.png": "0bae4ac0e796e78269446beb85b8d2cac1ce31f9453c62240862823fb809613d", "/js/api.js?v=2.11.2-dev.4": "655240be22aa99a181c471dd5a6cbad6f469cac6db6c495d61029f8f92b1c7e8", "/js/app.js?v=2.11.2-dev.4": "99c31357ac47c046cfb00a4eaa0fd587d2a21e07a6a56186b323707520428f3f", "/js/bells.js?v=2.11.2-dev.4": "51ffc2707ed3bc75dacb125324d10abff97ef9d3e771581ed2ec577fe88b88ad", "/js/boot.js?v=2.11.2-dev.4": "8c044b72f759442931657719eff33edc327eb0a3230abfb7c519dc7552a8770d", "/js/brand.js?v=2.11.2-dev.4": "be9c17a253eee1ed2f26b2358ada33ab020169e20de28b94f9c9ffb033d5b5da", "/js/calendar-config.js?v=2.11.2-dev.4": "fadfd8a86a9bd66e5d89dbc71570f83e816a88d3bb305d9bc7c0e9547f586cb0", "/js/dashboard.js?v=2.11.2-dev.4": "b0f7152147f110bd942c9f61e031222579b1b1ea149fe3148ca3d66f2e5eeddf", "/js/dialogs.js?v=2.11.2-dev.4": "4c56eaffdaf8204641144e151f0174bcdb8ad00b16e290f9d00eba7844974385", "/js/motion.js?v=2.11.2-dev.4": "888d4c78908f5dc227006ba61edbea93b74573912b76779e7dbcee10051d6144", "/js/onboarding.js?v=2.11.2-dev.4": "582adc4f745626c6d1cc3aa738457798fd8a16ee33fac05f07803255fc61c54a", "/js/power-schedule.js?v=2.11.2-dev.4": "1d5644863a2393ec1c07b055c21f5e1f459482c67c335de805499bb5b473b23e", "/js/pwa.js?v=2.11.2-dev.4": "6cef6b1167afa0450115219ea001a735851cd41bd63fd307e615d17adf63d0bf", "/js/requests.js?v=2.11.2-dev.4": "9bf3a74363ad92c530358ead4a91cc2f0ce7eeae895690034024769122aca525", "/js/schedule-share.js?v=2.11.2-dev.4": "c8b928bf4b50c9def857b495bcc638bc31dce2d493b1b8c17648526754b42be9", "/js/schedule.js?v=2.11.2-dev.4": "c08f59d0211902fc0855ad3bbf9fae158a3b2be79106da2d496bd46d96bdc30b", "/js/settings.js?v=2.11.2-dev.4": "4b136fe71173f7c32ebd7962493e746407265d9c2dc010723ffeada1fe744382", "/js/support.js?v=2.11.2-dev.4": "23f706224d11af4ca29f57bd84f80ffa7d883e1f587260b06534678d51989f50", "/js/tabs.js?v=2.11.2-dev.4": "320a2b7c34065efce088454313b7df9e54a0cf480c02564d9a3c8ff6d9a7449d", "/js/teacher-hints.js?v=2.11.2-dev.4": "ce346fd0885801217b3bf9cdf0496868f0fabd6bffd522613fcde94c477d6fd2", "/js/utils.js?v=2.11.2-dev.4": "80296486e59c9c1abeb6176838acb035857895b8fb4b1727684419894158a26f", "/manifest-test.json": "c22b0e7559e683835839a9f50a9cfad74a2ff6cc08f417ae194fa3dcc3b4bd2c", "/manifest.json": "1ca328a0070b66bdfb49fd6aa0b6ffca26d5239bddb8752dc328f5428f954ae4"};
const OPTIONAL_ASSETS = ["/pfp/1-192.webp", "/pfp/oddxq-192.webp"];
const TAB_PATHS = new Set(['/', '/index.html', '/schedule.html', '/settings.html']);

self.addEventListener('install', event => {
    event.waitUntil((async () => {
        // Reject a partial deployment before activating a mixed HTML/JS/CSS shell.
        const responses = await Promise.all(APP_SHELL.map(async url => {
            const response = await fetch(url, {cache:'reload'});
            if (!response.ok) throw new Error('Shell resource unavailable');
            if (url === '/' || url === '/about.html') {
                // The edge injects its analytics beacon into HTML. Validate the
                // release marker; frozen JS/CSS still require their exact hash.
                const html = await response.clone().text();
                if (!html.includes(`content="${RELEASE_VERSION}" name="mykep-build"`)) throw new Error('HTML build mismatch');
                return [url,response];
            }
            // Git checkouts can use LF or CRLF. Canonicalize only text line
            // endings; binary assets retain byte-for-byte verification.
            const bytes = /\.(?:js|css|json)(?:\?|$)/.test(url)
                ? new TextEncoder().encode((await response.clone().text()).replace(/\r\n/g,'\n'))
                : await response.clone().arrayBuffer();
            const digest = await crypto.subtle.digest('SHA-256', bytes);
            const hash = [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2,'0')).join('');
            if (hash !== SHELL_HASHES[url]) throw new Error('Shell build mismatch');
            return [url,response];
        }));
        const cache = await caches.open(CACHE_NAME);
        try {
            for (const [url, response] of responses) await cache.put(url, response);
        } catch (error) {
            // Quota/write failures must not strand a partial release forever.
            await caches.delete(CACHE_NAME);
            throw error;
        }
        await self.skipWaiting();
    })());
});

self.addEventListener('activate', event => {
    event.waitUntil((async () => {
        for (const name of await caches.keys()) {
            if (name.startsWith('mykep-cache-') && name !== CACHE_NAME) await caches.delete(name);
        }
        await self.clients.claim();
    })());
});

self.addEventListener('fetch', event => {
    const request = event.request;
    const url = new URL(request.url);
    if (request.method !== 'GET' || url.origin !== self.location.origin || url.pathname.startsWith('/api/')) return;
    if (request.mode === 'navigate') {
        const path = TAB_PATHS.has(url.pathname) ? '/' : url.pathname === '/about.html' ? '/about.html' : null;
        if (!path) return;
        // Cache /, not the redirected /index.html response. Keep HTML and assets on one version.
        event.respondWith(caches.open(CACHE_NAME).then(async cache => (await cache.match(path)) || fetch(request)));
        return;
    }
    const resource = url.pathname + url.search;
    if (OPTIONAL_ASSETS.includes(resource)) {
        event.respondWith(caches.open(CACHE_NAME).then(async cache => {
            const cached = await cache.match(request);
            if (cached) return cached;
            const response = await fetch(request);
            if (response.ok) {
                try { await cache.put(request, response.clone()); }
                catch (error) { console.warn('Optional image cache unavailable:', error); }
            }
            return response;
        }));
        return;
    }
    if (!APP_SHELL.includes(resource)) return;
    // Shell resources are frozen by CACHE_NAME and versioned asset URLs.
    // A new worker precaches the next release before replacing this cache.
    event.respondWith(caches.open(CACHE_NAME).then(async cache =>
        (await cache.match(request)) || fetch(request)));
});
