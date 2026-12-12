/**
 * O'Reilly Ingest — Humble Bundle import page.
 *
 * Flow: paste bundle URL -> GET /api/humble -> checklist of books found on
 * O'Reilly -> "Download Selected" queues /api/download + /api/progress
 * sequentially (the server handles one download at a time).
 */

const API = '';

let queueRunning = false;
let cancelQueue = false;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function esc(text) {
    return String(text ?? '')
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function sleep(ms) {
    return new Promise(resolve => setTimeout(resolve, ms));
}

function getHighResCoverUrl(bookId) {
    return `https://learning.oreilly.com/covers/urn:orm:book:${bookId}/400w/`;
}

// ---------------------------------------------------------------------------
// Auth status + cookie modal (shared behaviour with the search page)
// ---------------------------------------------------------------------------

async function checkAuth() {
    try {
        const res = await fetch(`${API}/api/status`);
        const data = await res.json();
        const el = document.getElementById('auth-status');
        const loginBtn = document.getElementById('login-btn');
        const statusDot = el.querySelector('.status-dot');
        const statusText = el.querySelector('.status-text');

        if (data.valid) {
            if (statusText) statusText.textContent = 'Session Valid';
            statusDot.className = 'status-dot w-2 h-2 rounded-full bg-emerald-500';
            el.className = 'flex items-center gap-2 text-sm text-emerald-600';
            loginBtn.classList.add('hidden');
        } else {
            if (statusText) statusText.textContent = data.reason || 'Invalid';
            statusDot.className = 'status-dot w-2 h-2 rounded-full bg-amber-500';
            el.className = 'flex items-center gap-2 text-sm text-amber-600';
            loginBtn.classList.remove('hidden');
        }
    } catch (err) {
        console.error('Auth check failed:', err);
    }
}

function showCookieModal() {
    document.getElementById('cookie-modal').classList.remove('hidden');
    document.getElementById('cookie-input').value = '';
    document.getElementById('cookie-error').classList.add('hidden');
    document.body.style.overflow = 'hidden';
}

function hideCookieModal() {
    document.getElementById('cookie-modal').classList.add('hidden');
    document.body.style.overflow = '';
}

async function saveCookies() {
    const input = document.getElementById('cookie-input').value.trim();
    const errorEl = document.getElementById('cookie-error');

    if (!input) {
        errorEl.textContent = 'Please paste your cookie JSON';
        errorEl.classList.remove('hidden');
        return;
    }

    let cookies;
    try {
        cookies = JSON.parse(input);
        if (typeof cookies !== 'object' || Array.isArray(cookies)) {
            throw new Error('Must be a JSON object');
        }
    } catch (e) {
        errorEl.textContent = 'Invalid JSON format: ' + e.message;
        errorEl.classList.remove('hidden');
        return;
    }

    try {
        const res = await fetch(`${API}/api/cookies`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(cookies)
        });
        const data = await res.json();

        if (data.error) {
            errorEl.textContent = data.error;
            errorEl.classList.remove('hidden');
            return;
        }

        hideCookieModal();
        checkAuth();
    } catch (err) {
        errorEl.textContent = 'Failed to save cookies';
        errorEl.classList.remove('hidden');
    }
}

// ---------------------------------------------------------------------------
// Bundle loading + rendering
// ---------------------------------------------------------------------------

async function loadBundle() {
    const input = document.getElementById('bundle-url-input');
    const btn = document.getElementById('load-bundle-btn');
    const url = input.value.trim();

    if (!url) {
        input.classList.add('animate-shake');
        setTimeout(() => input.classList.remove('animate-shake'), 500);
        return;
    }

    btn.disabled = true;
    btn.textContent = 'Loading...';

    const notice = document.getElementById('bundle-notice');
    const container = document.getElementById('bundle-items');
    notice.classList.add('hidden');
    notice.innerHTML = '';
    container.innerHTML = `
        <div class="text-center py-16 text-zinc-400">
            <svg class="animate-spin h-6 w-6 mx-auto mb-3 text-oreilly-blue" viewBox="0 0 24 24">
                <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4" fill="none"/>
                <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"/>
            </svg>
            <p class="text-sm">Fetching the bundle and matching books on O'Reilly...</p>
            <p class="text-xs mt-1">Searching the library takes a few seconds per book.</p>
        </div>
    `;

    try {
        const res = await fetch(`${API}/api/humble?url=${encodeURIComponent(url)}`);
        const data = await res.json();

        if (data.error) {
            container.innerHTML = '';
            showNotice('red', `Failed to load bundle: ${esc(data.error)}`);
            document.getElementById('download-bar').classList.add('hidden');
            return;
        }

        renderBundle(data);
    } catch (err) {
        container.innerHTML = '';
        showNotice('red', 'Failed to load bundle. Please try again.');
        document.getElementById('download-bar').classList.add('hidden');
    } finally {
        btn.disabled = false;
        btn.textContent = 'Load';
    }
}

function showNotice(color, html) {
    const notice = document.getElementById('bundle-notice');
    const styles = {
        amber: 'bg-amber-50 border-amber-200 text-amber-800',
        red: 'bg-red-50 border-red-200 text-red-700',
        zinc: 'bg-zinc-50 border-zinc-200 text-zinc-600',
    };
    notice.className = `mb-4 px-4 py-3 rounded-xl border text-sm ${styles[color] || styles.zinc}`;
    notice.innerHTML = html;
}

function renderBundle(data) {
    const container = document.getElementById('bundle-items');
    const items = data.items || [];
    const found = items.filter(item => item.match).length;

    container.innerHTML = '';

    const header = document.createElement('div');
    header.className = 'mb-4 px-1';
    header.innerHTML = `
        <h2 class="text-lg font-semibold text-zinc-900 leading-snug">${esc(data.bundle_title || 'Humble Bundle')}</h2>
        <p class="text-sm mt-0.5"><span class="font-medium text-zinc-700">${found}</span> of ${items.length} books found on O'Reilly</p>
    `;
    container.appendChild(header);

    if (data.search_error) {
        showNotice('amber', `
            ${esc(data.search_error)} Books are listed but not matched.
            <button id="notice-set-cookies" class="underline font-medium ml-1">Set Cookies</button>
        `);
        const setBtn = document.getElementById('notice-set-cookies');
        if (setBtn) setBtn.onclick = showCookieModal;
    }

    for (const item of items) {
        container.appendChild(createItemRow(item));
    }

    updateSelectedCount();
    document.getElementById('download-bar').classList.toggle('hidden', found === 0);
}

function createItemRow(item) {
    const match = item.match;
    const row = document.createElement('article');
    row.className = 'humble-row flex items-center gap-4 p-3.5 rounded-xl border transition-all duration-200 '
        + (match
            ? 'bg-white border-zinc-200 hover:border-zinc-300 hover:shadow-card-hover'
            : 'bg-zinc-50/60 border-dashed border-zinc-200 opacity-70');
    row.dataset.bookId = match ? match.id : '';

    const coverUrl = match
        ? (match.cover_url || getHighResCoverUrl(match.id))
        : '';
    const coverHTML = coverUrl
        ? `<img src="${esc(coverUrl)}" alt="" class="w-10 h-14 object-cover rounded shadow-sm flex-shrink-0" loading="lazy" onerror="this.style.visibility='hidden'">`
        : `<div class="w-10 h-14 rounded bg-zinc-200 flex-shrink-0"></div>`;

    const subtitleParts = [];
    if (item.authors?.length) subtitleParts.push(esc(item.authors.join(', ')));
    if (match && item.title !== match.title) {
        subtitleParts.push(`<span class="text-oreilly-blue-dark">on O'Reilly: ${esc(match.title)}</span>`);
    }

    const rightHTML = match
        ? `<span class="row-status text-xs font-medium text-zinc-400 flex-shrink-0 max-w-[40%] text-right"></span>`
        : `<span class="text-xs font-medium text-amber-600 bg-amber-50 px-2 py-1 rounded-md flex-shrink-0">not found on O'Reilly</span>`;

    row.innerHTML = `
        ${match ? `
        <label class="flex items-center gap-4 flex-1 min-w-0 cursor-pointer">
            <input type="checkbox" class="humble-check w-4 h-4 rounded border-zinc-300 text-oreilly-blue focus:ring-oreilly-blue/20 flex-shrink-0" checked>
            ${coverHTML}
            <div class="flex-1 min-w-0">
                <h3 class="text-[0.9375rem] font-semibold text-zinc-900 leading-snug truncate">${esc(item.title)}</h3>
                ${subtitleParts.length ? `<p class="text-sm text-zinc-500 truncate">${subtitleParts.join(' • ')}</p>` : ''}
            </div>
        </label>
        ${rightHTML}
        ` : `
        <div class="flex items-center gap-4 flex-1 min-w-0">
            <span class="w-4 flex-shrink-0"></span>
            ${coverHTML}
            <div class="flex-1 min-w-0">
                <h3 class="text-[0.9375rem] font-semibold text-zinc-500 leading-snug truncate">${esc(item.title)}</h3>
                ${subtitleParts.length ? `<p class="text-sm text-zinc-400 truncate">${subtitleParts.join(' • ')}</p>` : ''}
            </div>
        </div>
        `}
    `;

    const checkbox = row.querySelector('.humble-check');
    if (checkbox) checkbox.addEventListener('change', updateSelectedCount);
    return row;
}

function updateSelectedCount() {
    const checked = document.querySelectorAll('.humble-row .humble-check:checked').length;
    document.getElementById('selected-count').textContent = checked ? `${checked} selected` : '';
    const btn = document.getElementById('download-selected-btn');
    if (!queueRunning) btn.disabled = checked === 0;
}

// ---------------------------------------------------------------------------
// Download queue (server processes one download at a time)
// ---------------------------------------------------------------------------

function setRowStatus(row, text, cls) {
    const el = row.querySelector('.row-status');
    if (el) {
        el.textContent = text;
        el.className = `row-status text-xs font-medium flex-shrink-0 max-w-[40%] text-right ${cls || 'text-zinc-400'}`;
    }
}

async function downloadSelected() {
    if (queueRunning) return;
    const rows = Array.from(document.querySelectorAll('.humble-row .humble-check:checked'))
        .map(cb => cb.closest('.humble-row'))
        .filter(row => row.dataset.bookId);

    if (!rows.length) return;

    const format = document.getElementById('format-select').value;
    const btn = document.getElementById('download-selected-btn');
    const cancelBtn = document.getElementById('cancel-queue-btn');

    queueRunning = true;
    cancelQueue = false;
    btn.disabled = true;
    cancelBtn.classList.remove('hidden');

    let done = 0, failed = 0;
    for (const row of rows) {
        if (cancelQueue) {
            setRowStatus(row, 'skipped', 'text-zinc-400');
            continue;
        }
        const checkbox = row.querySelector('.humble-check');
        checkbox.disabled = true;
        setRowStatus(row, 'queued', 'text-zinc-400');

        try {
            setRowStatus(row, 'starting...', 'text-oreilly-blue');
            await startDownload(row.dataset.bookId, format);
            await pollUntilSettled(row);
            done += 1;
            setRowStatus(row, '✓ done', 'text-emerald-600');
        } catch (err) {
            failed += 1;
            setRowStatus(row, `✗ ${err.message}`, 'text-red-600');
        } finally {
            checkbox.disabled = false;
        }
    }

    queueRunning = false;
    btn.disabled = false;
    cancelBtn.classList.add('hidden');
    if (cancelQueue) {
        showNotice('zinc', `Queue cancelled — ${done} downloaded, ${failed} failed.`);
    } else {
        showNotice(done && !failed ? 'zinc' : 'amber',
            `Queue finished — ${done} downloaded, ${failed} failed.`);
    }
}

async function startDownload(bookId, format) {
    // A leftover download from another page may still be running: retry on 409.
    for (let attempt = 0; attempt < 60; attempt++) {
        const res = await fetch(`${API}/api/download`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ book_id: bookId, format })
        });
        const data = await res.json();
        if (!data.error) return;
        if (data.error.toLowerCase().includes('in progress')) {
            await sleep(1500);
            continue;
        }
        throw new Error(data.error);
    }
    throw new Error('server busy');
}

async function pollUntilSettled(row) {
    while (true) {
        await sleep(700);
        if (cancelQueue) throw new Error('cancelled');
        let data;
        try {
            const res = await fetch(`${API}/api/progress`);
            data = await res.json();
        } catch (err) {
            continue; // transient polling failure
        }

        if (data.status === 'completed') return;
        if (data.status === 'cancelled') throw new Error('cancelled');
        if (data.status === 'error') throw new Error(data.error || 'download failed');

        const parts = [];
        if (typeof data.percentage === 'number') parts.push(`${data.percentage}%`);
        if (data.current_chapter && data.total_chapters) {
            parts.push(`ch ${data.current_chapter}/${data.total_chapters}`);
        }
        setRowStatus(row, parts.join(' ') || (data.status || 'downloading'), 'text-oreilly-blue');
    }
}

async function cancelDownloads() {
    cancelQueue = true;
    const cancelBtn = document.getElementById('cancel-queue-btn');
    cancelBtn.disabled = true;
    cancelBtn.textContent = 'Cancelling...';
    try {
        await fetch(`${API}/api/cancel`, { method: 'POST' });
    } catch (err) {
        console.error('Cancel request failed:', err);
    }
    cancelBtn.disabled = false;
    cancelBtn.textContent = 'Cancel';
}

// ---------------------------------------------------------------------------
// Init
// ---------------------------------------------------------------------------

document.addEventListener('DOMContentLoaded', () => {
    checkAuth();

    // Cookie modal
    document.getElementById('login-btn').onclick = showCookieModal;
    document.getElementById('cancel-modal-btn').onclick = hideCookieModal;
    document.getElementById('save-cookies-btn').onclick = saveCookies;
    document.getElementById('cookie-modal').onclick = (e) => {
        if (e.target.id === 'cookie-modal') hideCookieModal();
    };

    const copyBtn = document.getElementById('copy-command-btn');
    if (copyBtn) {
        copyBtn.onclick = async () => {
            const command = document.getElementById('cookie-command').textContent;
            try {
                await navigator.clipboard.writeText(command);
                copyBtn.textContent = 'Copied!';
            } catch {
                copyBtn.textContent = 'Copy failed';
            }
            copyBtn.disabled = true;
            setTimeout(() => {
                copyBtn.textContent = 'Copy';
                copyBtn.disabled = false;
            }, 2000);
        };
    }

    // Bundle loading
    const urlInput = document.getElementById('bundle-url-input');
    document.getElementById('load-bundle-btn').onclick = loadBundle;
    urlInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
            e.preventDefault();
            loadBundle();
        }
    });

    // Downloads
    document.getElementById('download-selected-btn').onclick = downloadSelected;
    document.getElementById('cancel-queue-btn').onclick = cancelDownloads;
});
