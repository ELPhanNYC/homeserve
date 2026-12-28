// Files page: a small Google Drive-style browser for the shared folder.

const urls = document.getElementById('share').dataset;
const $ = (id) => document.getElementById(id);

const DRAG_TYPE = 'application/x-homeserve-item';
const KINDS = {
    image: 'jpg jpeg png gif webp heic heif bmp svg tif tiff raw',
    video: 'mp4 mov mkv avi webm m4v',
    audio: 'mp3 wav flac m4a aac ogg opus',
    doc: 'pdf doc docx txt md rtf odt xls xlsx csv ods ppt pptx odp',
    archive: 'zip rar 7z tar gz xz bz2 iso',
};
const KIND_OF = new Map(Object.entries(KINDS).flatMap(([kind, exts]) => exts.split(' ').map((e) => [e, kind])));
const FOLDER_ICON = 'M10 4H4a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-8z';
const FILE_ICON = 'M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zm-1 7V3.5L18.5 9z';

let free = Infinity;
let loadId = 0;
let lastData = null;

// ---------- helpers ----------

function formatBytes(bytes) {
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0;
    while (bytes >= 1024 && i < units.length - 1) {
        bytes /= 1024;
        i++;
    }
    return `${bytes.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
}

const formatDate = (secs) =>
    new Date(secs * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });

function el(tag, props = {}, ...children) {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children);
    return node;
}

function icon(entry) {
    const ext = entry.name.split('.').pop().toLowerCase();
    const kind = entry.is_dir ? 'folder' : KIND_OF.get(ext) || 'file';
    const box = el('template');
    box.innerHTML = `<svg class="item-icon ${kind}" viewBox="0 0 24 24" aria-hidden="true"><path d="${entry.is_dir ? FOLDER_ICON : FILE_ICON}"/></svg>`;
    return box.content.firstChild;
}

const join = (folder, name) => (folder ? `${folder}/${name}` : name);
const parentOf = (path) => path.split('/').slice(0, -1).join('/');
const nameOf = (path) => path.split('/').pop();
const query = (params) => new URLSearchParams(params).toString();

const downloadUrl = (path) => `${urls.download}?${query({ path })}`;

const putJson = (url, body) => fetch(url, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
});

// storage throws when the browser blocks site data
const prefs = {
    get(key, fallback) {
        try { return localStorage.getItem(`homeserve-files-${key}`) || fallback; } catch { return fallback; }
    },
    set(key, value) {
        try { localStorage.setItem(`homeserve-files-${key}`, value); } catch { /* lasts for this visit */ }
    },
};

// Folder and page live in the URL hash (#Photos/2026?page=2), so Back, refresh
// and bookmarks work. Names are encoded, so "?" can only be the separator.
// The trash is #?view=trash.
function place() {
    const [path, params] = location.hash.slice(1).split('?');
    let decoded = '';
    try { decoded = decodeURIComponent(path); } catch { /* mangled link: show the top */ }
    const query = new URLSearchParams(params);
    return { path: decoded, page: Number(query.get('page')) || 1, trash: query.get('view') === 'trash' };
}

const currentPath = () => place().path;

function hashFor(path, page = 1, trash = false) {
    if (trash) return `#?view=trash${page > 1 ? `&page=${page}` : ''}`;
    const encoded = path.split('/').map(encodeURIComponent).join('/');
    return `#${encoded}${page > 1 ? `?page=${page}` : ''}`;
}

function setStatus(text, isError = false) {
    $('share-status').textContent = text;
    $('share-status').classList.toggle('error', isError);
}

// ---------- listing ----------

function renderCrumbs(path, trash) {
    const crumb = (target, text) => {
        const a = el('a', { href: hashFor(target), textContent: text, title: text, draggable: false });
        a.dataset.folder = target;
        return a;
    };
    const nodes = [crumb('', 'Shared files')];
    let walked = '';
    for (const part of path.split('/').filter(Boolean)) {
        walked = join(walked, part);
        nodes.push(el('span', { textContent: '›', ariaHidden: 'true' }), crumb(walked, part));
    }
    if (trash) {
        nodes.push(el('span', { textContent: '›', ariaHidden: 'true' }),
            el('a', { href: hashFor('', 1, true), textContent: 'Trash', draggable: false }));
    }
    nodes[nodes.length - 1].setAttribute('aria-current', 'page');
    $('crumbs').replaceChildren(...nodes);
}

function setUpItem(node, target, entry) {
    node.classList.add('item');
    node.draggable = true;
    node.dataset.path = target;
    if (entry.is_dir) node.dataset.folder = target;
    return node;
}

// the icon, or for photos a small picture that falls back to the icon
function picture(target, entry) {
    if (entry.preview !== 'image') return icon(entry);
    // SVGs are drawn by the browser, and are small enough to use as they are
    const url = /\.svg$/i.test(entry.name) ? urls.preview : urls.thumbnail;
    const img = el('img', { loading: 'lazy', decoding: 'async', alt: '', draggable: false });
    img.onerror = () => img.replaceWith(icon(entry));
    // after loading="lazy", or the browser fetches it straight away
    img.src = `${url}?${query({ path: target, v: entry.modified })}`;
    return img;
}

function itemLink(target, entry, visual = icon(entry)) {
    const props = entry.is_dir
        ? { href: hashFor(target) }
        : { href: downloadUrl(target), download: entry.name };
    // the row or tile is what gets dragged, not the link inside it
    return el('a', { ...props, title: entry.name, draggable: false },
        visual, el('span', { className: 'item-name', textContent: entry.name }));
}

const moreButton = (entry) =>
    el('button', { type: 'button', className: 'more', textContent: '⋮', ariaLabel: `Actions for ${entry.name}` });

function trashView(entries) {
    const rows = entries.map((entry) => {
        const restoreButton = el('button', { type: 'button', className: 'secondary-button', textContent: 'Restore' });
        restoreButton.addEventListener('click', () => restore(entry.id));
        return el('tr', {},
            el('td', { className: 'name', title: entry.name },
                icon(entry), el('span', { className: 'item-name', textContent: entry.name })),
            el('td', { className: 'muted', textContent: entry.folder || 'Shared files', title: entry.folder }),
            el('td', { className: 'num muted', textContent: formatDate(entry.deleted) }),
            el('td', { className: 'num' }, restoreButton));
    });
    return el('table', { className: 'data-table file-table trash-table' },
        el('thead', {}, el('tr', {},
            el('th', { textContent: 'Name' }),
            el('th', { textContent: 'Was in' }),
            el('th', { className: 'num', textContent: 'Deleted' }),
            el('th', { ariaLabel: 'Actions' }))),
        el('tbody', {}, ...rows));
}

// EXIF dates have no timezone, so this shows the time on the camera's clock
const takenText = (entry) => (entry.taken ? formatDate(new Date(entry.taken) / 1000) : '');

// filled in by loadDates() once they arrive
function takenLabel(entry, tag, props) {
    const node = el(tag, { ...props, textContent: takenText(entry) });
    node.dataset.taken = entry.name;
    return node;
}

async function loadDates(data, url) {
    if (!data.entries.some((e) => e.preview === 'image')) return;
    try {
        const res = await fetch(url, { cache: 'no-store' });
        if (!res.ok) return;
        const dates = await res.json();
        for (const entry of data.entries) entry.taken = dates[entry.name];
    } catch {
        return; // only an extra; the list works without it
    }
    if (viewer.open) showNote();
    if (data !== lastData) return; // another folder was opened meanwhile
    const byName = new Map(data.entries.map((e) => [e.name, e]));
    $('items').querySelectorAll('[data-taken]').forEach((node) => {
        node.textContent = takenText(byName.get(node.dataset.taken));
    });
}

function listView(path, entries) {
    const photos = entries.some((e) => e.preview === 'image');
    const uploaders = entries.some((e) => e.uploader);
    const rows = entries.map((entry) => {
        const target = join(path, entry.name);
        const when = formatDate(entry.modified);
        return setUpItem(el('tr', {},
            el('td', { className: 'name' }, itemLink(target, entry)),
            ...(uploaders ? [el('td', { className: 'muted by', textContent: entry.uploader || '', title: entry.uploader || '' })] : []),
            el('td', { className: 'num muted', textContent: entry.is_dir ? '–' : formatBytes(entry.size) }),
            ...(photos ? [takenLabel(entry, 'td', { className: 'num muted date' })] : []),
            el('td', { className: 'num muted date', textContent: when }),
            el('td', {}, moreButton(entry))), target, entry);
    });
    return el('table', { className: 'data-table file-table' },
        el('thead', {}, el('tr', {},
            el('th', { textContent: 'Name' }),
            ...(uploaders ? [el('th', { className: 'by', textContent: 'Uploaded by' })] : []),
            el('th', { className: 'num size', textContent: 'Size' }),
            ...(photos ? [el('th', { className: 'num date', textContent: 'Taken' })] : []),
            el('th', { className: 'num date', textContent: 'Modified' }),
            el('th', { ariaLabel: 'Actions' }))),
        el('tbody', {}, ...rows));
}

function gridView(path, entries) {
    return el('div', { className: 'file-grid' }, ...entries.map((entry) => {
        const target = join(path, entry.name);
        const visual = el('div', { className: 'tile-picture' }, picture(target, entry));
        const link = itemLink(target, entry, visual);
        if (entry.preview === 'image') link.append(takenLabel(entry, 'span', { className: 'tile-date' }));
        return setUpItem(el('div', {}, link, moreButton(entry)), target, entry);
    }));
}

function render() {
    const view = prefs.get('view', 'list');
    document.querySelectorAll('[data-view]').forEach((b) =>
        b.setAttribute('aria-pressed', String(b.dataset.view === view)));
    if (!lastData) return;

    const { path, trash, entries, count, start, page, pages } = lastData;
    let content;
    if (!entries.length) {
        content = el('p', { className: 'empty', textContent: trash
            ? 'The trash is empty.' : 'This folder is empty. Drop files or folders here to upload them.' });
    } else if (trash) content = trashView(entries);
    else content = (view === 'grid' ? gridView : listView)(path, entries);
    $('items').replaceChildren(content);
    $('page-range').textContent = count ? `${start + 1}–${start + entries.length} of ${count}` : '';
    $('prev-page').disabled = page <= 1;
    $('next-page').disabled = page >= pages;
}

async function load() {
    const { path, page, trash } = place();
    const [sort, order] = $('sort').value.split('-');
    const id = ++loadId;
    renderCrumbs(path, trash);
    $('share').classList.toggle('in-trash', trash);
    const per_page = $('per-page').value;
    const url = trash ? `${urls.trash}?${query({ page, per_page })}`
        : `${urls.list}?${query({ path, page, sort, order, per_page })}`;
    try {
        let res;
        for (;;) {
            res = await fetch(url, { cache: 'no-store' });
            if (id !== loadId) return; // another folder was opened meanwhile
            if (res.status !== 202) break;
            // sorting by date taken has to open every photo in the folder once
            const { left, total } = await res.json();
            if (id !== loadId) return;
            $('items').replaceChildren(el('p', { className: 'empty',
                textContent: 'Reading when these photos were taken. This is only slow the first time.' }));
            setStatus(`${left.toLocaleString()} of ${total.toLocaleString()} left to read…`);
        }
        if (!res.ok) throw new Error(await errorMessage(res));
        const data = await res.json();
        if (id !== loadId) return;
        lastData = { path, trash, ...data };
        if (!trash) free = data.free;
        render();
        if (!trash && sort !== 'taken') loadDates(lastData, `${urls.dates}?${query({ path, page, sort, order, per_page })}`);
        setStatus(trash ? `Items are deleted for good after ${data.days} days` : `${formatBytes(free)} available`);
    } catch (err) {
        if (id !== loadId) return;
        lastData = null;
        $('items').replaceChildren();
        $('page-range').textContent = '';
        $('prev-page').disabled = $('next-page').disabled = true;
        setStatus(err.message, true);
    }
}

// setting an unchanged hash fires no event, so reload by hand in that case
function goToPage(page) {
    const at = place();
    if (at.page === page) load();
    else location.hash = hashFor(at.path, page, at.trash);
}

$('prev-page').addEventListener('click', () => goToPage(lastData.page - 1));
$('next-page').addEventListener('click', () => goToPage(lastData.page + 1));

for (const id of ['sort', 'per-page']) {
    const select = $(id);
    const saved = prefs.get(id, select.value);
    if ([...select.options].some((o) => o.value === saved)) select.value = saved;
    select.addEventListener('change', () => {
        prefs.set(id, select.value);
        goToPage(1);
    });
}

document.querySelectorAll('[data-view]').forEach((b) => b.addEventListener('click', () => {
    prefs.set('view', b.dataset.view);
    render();
}));

// the whole row or tile is clickable, not just the name
$('items').addEventListener('click', (e) => {
    const link = e.target.closest('a');
    const item = e.target.closest('.item');
    if (!item || e.target.closest('button')) return;
    if (!link) item.querySelector('a').click();
    else if (item.dataset.folder === undefined && !e.ctrlKey && !e.metaKey && !e.shiftKey) {
        // links still point at the download, for "Save link as" and the like
        e.preventDefault();
        openViewer(item.dataset.path);
    }
});

// ---------- viewer ----------

const viewer = $('viewer');
let viewing = { path: '', files: [], index: 0 };

function noPreview(message) {
    $('viewer-body').replaceChildren(el('div', { className: 'viewer-empty' },
        icon(viewing.files[viewing.index]), el('p', { textContent: message })));
}

async function showText(url, isCurrent) {
    const box = el('pre', { textContent: 'Loading…', tabIndex: 0 });
    $('viewer-body').replaceChildren(box);
    try {
        const res = await fetch(url);
        if (!res.ok) throw new Error(await errorMessage(res));
        const text = await res.text();
        if (!isCurrent()) return;
        box.textContent = text;
        if (res.headers.get('X-Truncated')) {
            box.append(el('p', { className: 'muted', textContent: 'Only the start is shown. Download the file to see the rest.' }));
        }
    } catch (err) {
        if (isCurrent()) noPreview(err.message);
    }
}

function showNote() {
    const entry = viewing.files[viewing.index];
    const taken = takenText(entry);
    $('viewer-note').textContent = [taken && `Taken ${taken}`, entry.uploader && `Uploaded by ${entry.uploader}`,
        formatBytes(entry.size)].filter(Boolean).join(' · ');
}

function showFile(index) {
    viewing.index = index;
    const entry = viewing.files[index];
    const path = join(viewing.path, entry.name);
    // the date makes a replaced file a new address, not a cached old one
    const url = `${urls.preview}?${query({ path, v: entry.modified })}`;
    const isCurrent = () => viewer.open && viewing.files[viewing.index] === entry;
    const failed = (message) => () => { if (isCurrent()) noPreview(message); };

    $('viewer-name').textContent = entry.name;
    showNote();
    $('viewer-download').href = downloadUrl(path);
    $('viewer-download').download = entry.name;
    $('viewer-prev').disabled = index === 0;
    $('viewer-next').disabled = index === viewing.files.length - 1;
    stopMedia();

    if (entry.preview === 'image') {
        $('viewer-body').replaceChildren(el('img', { src: url, alt: entry.name,
            onerror: failed('This image couldn\'t be shown.') }));
    } else if (entry.preview === 'video' || entry.preview === 'audio') {
        $('viewer-body').replaceChildren(el(entry.preview, { src: url, controls: true, autoplay: true,
            playsInline: true, onerror: failed('Your browser can\'t play this file. Download it to open it in another app.') }));
    } else if (entry.preview === 'pdf' && navigator.pdfViewerEnabled !== false) {
        $('viewer-body').replaceChildren(el('iframe', { src: url, title: entry.name }));
    } else if (entry.preview === 'text') {
        showText(url, isCurrent);
    } else {
        noPreview(entry.preview === 'pdf' ? 'This browser can\'t show PDFs here. Download it to open it.'
            : 'No preview for this type of file.');
    }
}

// a removed <video> keeps playing and downloading unless it's told to stop
function stopMedia() {
    $('viewer-body').querySelectorAll('video, audio').forEach((m) => {
        m.onerror = null;
        m.pause();
        m.removeAttribute('src');
        m.load();
    });
}

function openViewer(path) {
    // a copy, since the list can refresh while the viewer is open
    const files = lastData.entries.filter((e) => !e.is_dir);
    viewing = { path: lastData.path, files, index: 0 };
    // an extra history step, so Back on a phone closes the viewer
    history.pushState({ viewer: true }, '');
    viewer.showModal();
    showFile(files.findIndex((f) => join(lastData.path, f.name) === path));
}

function step(by) {
    const next = viewing.index + by;
    if (next >= 0 && next < viewing.files.length) showFile(next);
}

$('viewer-prev').addEventListener('click', () => step(-1));
$('viewer-next').addEventListener('click', () => step(1));
$('viewer-close').addEventListener('click', () => viewer.close());
// clicking the empty space around the file closes it
$('viewer-body').addEventListener('click', (e) => { if (e.target === $('viewer-body')) viewer.close(); });

viewer.addEventListener('keydown', (e) => {
    // arrows already seek in media and scroll in text
    if (e.target.closest('video, audio, pre')) return;
    if (e.key === 'ArrowLeft') step(-1);
    if (e.key === 'ArrowRight') step(1);
});

viewer.addEventListener('close', () => {
    stopMedia();
    $('viewer-body').replaceChildren();
    if (history.state?.viewer) history.back();
});

window.addEventListener('popstate', () => { if (viewer.open && !history.state?.viewer) viewer.close(); });

// ---------- toast ----------

let toastTimer = null;

function toast(text, undo) {
    $('toast-text').textContent = text;
    $('toast-undo').hidden = !undo;
    $('toast-undo').onclick = () => { $('toast').hidden = true; undo(); };
    $('toast').hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { $('toast').hidden = true; }, 8000);
}

// ---------- moving, renaming, trash ----------

// sends a change, then refreshes. Returns the response, or null if it failed.
async function change(url, body) {
    let res = null;
    try {
        res = await putJson(url, body);
        if (!res.ok) throw new Error(await errorMessage(res));
    } catch (err) {
        res = null;
        toast(err.message);
    }
    load();
    return res;
}

async function restore(id) {
    const res = await change(urls.restore, { id });
    if (!res) return;
    const { path } = await res.json();
    toast(`Restored "${nameOf(path)}" to ${nameOf(parentOf(path)) || 'Shared files'}`);
}

async function trash(path) {
    const res = await change(urls.trash, { path });
    if (!res) return;
    const { id } = await res.json();
    toast(`Moved "${nameOf(path)}" to trash`, () => restore(id));
}

async function move(path, to, isUndo = false) {
    if (!await change(urls.move, { path, to })) return;
    toast(`Moved "${nameOf(path)}" to ${to ? nameOf(to) : 'Shared files'}`,
        isUndo ? null : () => move(join(to, nameOf(path)), parentOf(path), true));
}

// ---------- uploads ----------

// fetch() can't report upload progress, so this uses XHR. The file is the raw
// request body, which lets the server write it straight to disk.
function send(path, file, onProgress) {
    return new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open('PUT', `${urls.upload}?${query({ path, name: file.name })}`);
        xhr.upload.onprogress = (e) => onProgress(e.loaded, e.total);
        xhr.onload = async () => {
            if (xhr.status === 201) resolve(JSON.parse(xhr.responseText).name);
            else reject(new Error(await errorMessage({ status: xhr.status, text: async () => xhr.responseText })));
        };
        xhr.onerror = () => reject(new Error('Connection lost.'));
        xhr.send(file);
    });
}

const queue = [];
const MAX_DONE_ROWS = 50;
let uploading = false;
let stats = { total: 0, done: 0, failed: 0 };
let lastRefresh = 0;

// A dropped folder's own subfolders have to exist before files go in them.
// One that's already there is fine: the contents get merged, like in Drive.
async function ensureFolder(base, relative, made) {
    let path = base;
    for (const name of relative.split('/').filter(Boolean)) {
        const next = join(path, name);
        if (!made.has(next)) {
            const res = await putJson(urls.folder, { path, name });
            if (!res.ok && res.status !== 409) throw new Error(await errorMessage(res));
            made.add(next);
        }
        path = next;
    }
    return path;
}

// items: [{ folder: 'path inside the drop', file }], or file: null for an
// empty folder
function enqueue(base, items) {
    if (!items.length) return;
    if (!uploading) {
        stats = { total: 0, done: 0, failed: 0 };
        $('uploads').replaceChildren();
    }
    const made = new Set();
    for (const item of items) queue.push({ base, made, ...item });
    stats.total += items.filter((i) => i.file).length;
    $('upload-panel').hidden = false;
    drain();
}

function renderUploadTitle() {
    const { total, done, failed } = stats;
    const problem = failed ? `, ${failed} failed` : '';
    $('upload-title').textContent = uploading
        ? `Uploading ${Math.min(done + failed + 1, total)} of ${total}${problem}`
        : `${done} of ${total} uploaded${problem}`;
    $('upload-close').disabled = uploading;
}

async function uploadOne({ base, made, folder, file }) {
    if (!file) return void await ensureFolder(base, folder, made);

    const state = el('span', { className: 'num muted', textContent: 'Starting…' });
    const bar = el('span');
    const row = el('li', {},
        el('div', { className: 'upload-line' },
            el('span', { className: 'item-name', textContent: file.name, title: join(folder, file.name) }), state),
        el('div', { className: 'row-meter' }, bar));
    $('uploads').prepend(row);
    try {
        if (file.size > free) throw new Error('Not enough free space on the server.');
        const path = await ensureFolder(base, folder, made);
        const saved = await send(path, file, (loaded, total) => {
            const percent = total ? (loaded / total) * 100 : 100;
            bar.style.width = `${percent}%`;
            state.textContent = percent < 100 ? `${percent.toFixed(0)}% of ${formatBytes(total)}` : 'Saving…';
        });
        bar.style.width = '100%';
        state.textContent = saved === file.name ? 'Done' : `Saved as ${saved}`;
        row.classList.add('done');
        stats.done++;
    } catch (err) {
        state.textContent = err.message;
        state.classList.add('failed');
        stats.failed++;
    }
    // a big folder would otherwise pile up thousands of rows; failures stay
    [...$('uploads').querySelectorAll('.done')].slice(MAX_DONE_ROWS).forEach((r) => r.remove());
}

async function drain() {
    if (uploading) return;
    uploading = true;
    let folderError = null;
    while (queue.length) {
        renderUploadTitle();
        try { await uploadOne(queue.shift()); } catch (err) { folderError = err.message; }
        if (Date.now() - lastRefresh > 2000) {
            lastRefresh = Date.now();
            load();
        }
    }
    uploading = false;
    renderUploadTitle();
    if (!stats.total) $('upload-panel').hidden = true;
    if (folderError) toast(folderError);
    load();
}

$('upload-close').addEventListener('click', () => { $('upload-panel').hidden = true; });
$('upload-toggle').addEventListener('click', () => {
    const collapsed = $('upload-panel').classList.toggle('collapsed');
    $('upload-toggle').textContent = collapsed ? '▴' : '▾';
    $('upload-toggle').setAttribute('aria-expanded', String(!collapsed));
    $('upload-toggle').setAttribute('aria-label', collapsed ? 'Expand uploads' : 'Collapse uploads');
});

window.addEventListener('beforeunload', (e) => { if (uploading) e.preventDefault(); });

// .DS_Store and friends come along with folders; the server refuses dotfiles
const isHidden = (path) => path.split('/').some((p) => p.startsWith('.'));

async function readEntry(entry, folder, out) {
    if (entry.name.startsWith('.')) return;
    if (entry.isFile) {
        out.push({ folder, file: await new Promise((ok, fail) => entry.file(ok, fail)) });
        return;
    }
    const inside = join(folder, entry.name);
    const reader = entry.createReader();
    let found = 0;
    for (;;) { // readEntries hands back at most 100 at a time
        const batch = await new Promise((ok, fail) => reader.readEntries(ok, fail));
        if (!batch.length) break;
        found += batch.length;
        for (const child of batch) await readEntry(child, inside, out);
    }
    if (!found) out.push({ folder: inside, file: null });
}

async function uploadDrop(dataTransfer, base) {
    // the item list empties as soon as the event ends, so take entries first
    const entries = [...dataTransfer.items].filter((i) => i.kind === 'file').map((i) => i.webkitGetAsEntry());
    const files = [...dataTransfer.files];
    const out = [];
    try {
        for (let i = 0; i < entries.length; i++) {
            if (entries[i]) await readEntry(entries[i], '', out);
            else if (files[i]) out.push({ folder: '', file: files[i] });
        }
    } catch {
        toast('Some of those files couldn\'t be read.');
    }
    if (!out.length && entries.length) toast('Hidden files can\'t be uploaded.');
    enqueue(base, out);
}

$('file-input').addEventListener('change', (e) => {
    enqueue(currentPath(), [...e.target.files].map((file) => ({ folder: '', file })));
    e.target.value = '';
});

$('folder-input').addEventListener('change', (e) => {
    enqueue(currentPath(), [...e.target.files]
        .filter((f) => !isHidden(f.webkitRelativePath))
        .map((file) => ({ folder: parentOf(file.webkitRelativePath), file })));
    e.target.value = '';
});

// ---------- drag and drop ----------

let dragged = null; // path of the item being moved
let marked = null;

const hasFiles = (e) => e.dataTransfer.types.includes('Files');

function mark(node) {
    if (node === marked) return;
    marked?.classList.remove('over');
    node?.classList.add('over');
    marked = node;
}

// where a drop would land: { node to highlight, folder or trash }, or null
function dropTarget(e) {
    if (dragged !== null && e.target.closest?.('#trash-link')) return { node: $('trash-link'), trash: true };
    const node = e.target.closest?.('[data-folder]');
    // #share has its own data-folder (an API address), so stop at items/crumbs
    const folderNode = node && node !== $('share') ? node : null;
    if (dragged !== null) {
        const to = folderNode?.dataset.folder;
        if (to === undefined || to === parentOf(dragged) || to === dragged || to.startsWith(`${dragged}/`)) return null;
        return { node: folderNode, folder: to };
    }
    if (!hasFiles(e) || place().trash) return null;
    return folderNode
        ? { node: folderNode, folder: folderNode.dataset.folder }
        : { node: $('share'), folder: currentPath() };
}

document.addEventListener('dragstart', (e) => {
    const item = e.target.closest?.('.item');
    if (!item) return;
    dragged = item.dataset.path;
    e.dataTransfer.clearData();
    e.dataTransfer.setData(DRAG_TYPE, dragged);
    e.dataTransfer.effectAllowed = 'move';
    item.classList.add('dragging');
});

document.addEventListener('dragend', () => {
    dragged = null;
    mark(null);
    document.querySelector('.dragging')?.classList.remove('dragging');
});

document.addEventListener('dragover', (e) => {
    const target = dropTarget(e);
    mark(target?.node || null);
    if (target) {
        e.preventDefault();
        e.dataTransfer.dropEffect = dragged !== null ? 'move' : 'copy';
    } else if (hasFiles(e)) {
        // otherwise the browser would open the file in place of this page
        e.preventDefault();
        e.dataTransfer.dropEffect = 'none';
    }
});

// relatedTarget is null only when the pointer leaves the window
document.addEventListener('dragleave', (e) => { if (!e.relatedTarget) mark(null); });

document.addEventListener('drop', (e) => {
    const target = dropTarget(e);
    mark(null);
    if (target || hasFiles(e)) e.preventDefault();
    if (!target) return;
    if (target.trash) trash(dragged);
    else if (dragged !== null) move(dragged, target.folder);
    else uploadDrop(e.dataTransfer, target.folder);
});

// ---------- "New" menu ----------

const menu = $('new-menu');
document.addEventListener('click', (e) => { if (!e.target.closest('#new-menu summary')) menu.open = false; });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') menu.open = false; });

$('pick-files').addEventListener('click', () => $('file-input').click());
$('pick-folder').addEventListener('click', () => $('folder-input').click());
$('new-folder').addEventListener('click', () => {
    const path = currentPath();
    askName('New folder', 'Create', '', (name) => putJson(urls.folder, { path, name }));
});

// ---------- name dialog ----------

let submitName = null; // sends the typed name, returning the response

function askName(title, button, initial, submit, selectTo = initial.length) {
    submitName = submit;
    $('name-title').textContent = title;
    $('name-submit').value = button;
    $('name-input').value = initial;
    $('name-error').textContent = '';
    $('name-dialog').showModal();
    $('name-input').setSelectionRange(0, selectTo);
}

$('name-cancel').addEventListener('click', () => $('name-dialog').close());

$('name-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
        const res = await submitName($('name-input').value);
        if (!res.ok) throw new Error(await errorMessage(res));
        $('name-dialog').close();
        load();
    } catch (err) {
        $('name-error').textContent = err.message;
    }
});

// ---------- item menu (the ⋮ button, or a right-click) ----------

const itemMenu = $('item-menu');
let menuItem = null;
const summarize = $('menu-summarize'); // only there when the assistant is set up

function openItemMenu(item, x, y) {
    menuItem = { path: item.dataset.path, isFolder: item.dataset.folder !== undefined, link: item.querySelector('a') };
    $('menu-open').textContent = menuItem.isFolder ? 'Open' : 'Preview';
    $('menu-download').hidden = menuItem.isFolder;
    if (summarize) {
        const entry = lastData?.entries.find((e) => e.name === nameOf(menuItem.path));
        summarize.hidden = menuItem.isFolder || !['text', 'pdf'].includes(entry?.preview);
    }
    itemMenu.hidePopover();
    itemMenu.showPopover();
    const { width, height } = itemMenu.getBoundingClientRect();
    itemMenu.style.left = `${Math.max(8, Math.min(x, window.innerWidth - width - 8))}px`;
    itemMenu.style.top = `${Math.max(8, Math.min(y, window.innerHeight - height - 8))}px`;
}

$('items').addEventListener('click', (e) => {
    const button = e.target.closest('.more');
    if (!button) return;
    const box = button.getBoundingClientRect();
    openItemMenu(button.closest('.item'), box.right - 170, box.bottom + 4);
});

$('items').addEventListener('contextmenu', (e) => {
    const item = e.target.closest('.item');
    if (!item) return;
    e.preventDefault();
    openItemMenu(item, e.clientX, e.clientY);
});

// it's placed at a fixed spot, so it would drift away from its item
window.addEventListener('scroll', () => itemMenu.hidePopover(), { passive: true });
itemMenu.addEventListener('click', () => itemMenu.hidePopover());

$('menu-open').addEventListener('click', () => menuItem.link.click());
$('menu-download').addEventListener('click', () => {
    el('a', { href: downloadUrl(menuItem.path), download: nameOf(menuItem.path) }).click();
});
summarize?.addEventListener('click', () => {
    // not in the address: a link from elsewhere must not be able to start one
    sessionStorage.setItem('homeserve-summarize', menuItem.path);
    location.href = summarize.dataset.url;
});
$('menu-trash').addEventListener('click', () => trash(menuItem.path));
$('menu-rename').addEventListener('click', () => {
    const { path, isFolder } = menuItem;
    const name = nameOf(path);
    const dot = name.lastIndexOf('.');
    // leave the extension unselected, so typing doesn't wipe it
    askName('Rename', 'Rename', name, (next) => putJson(urls.rename, { path, name: next }),
        !isFolder && dot > 0 ? dot : name.length);
});

window.addEventListener('hashchange', load);
render();
load();
