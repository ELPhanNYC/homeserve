// Assistant page. The conversation only exists here; the server keeps nothing.

const $ = (id) => document.getElementById(id);
const form = $('chat-form');
const input = $('chat-input');
const log = $('chat-log');
const web = $('chat-web'); // only there when web search is set up
const model = $('chat-model'); // only there when there's a choice

let messages = []; // what the model gets to see: {role, content}
let running = null; // the AbortController of the current answer

function addMessage(role, text) {
    const box = document.createElement('div');
    box.className = `chat-message ${role}`;
    const body = document.createElement('div');
    body.className = 'chat-text';
    // answers are added by renderMarkdown, which never writes HTML either
    body.textContent = text;
    const note = document.createElement('p');
    note.className = 'chat-note';
    const links = document.createElement('ol');
    links.className = 'chat-sources';
    box.append(body, links, note);
    log.append(box);
    box.scrollIntoView({ block: 'nearest' });
    return { box, body, links, note };
}

// The pages an answer is based on. They come from the search, not the model,
// which can make up addresses.
function showSources(list, sources) {
    list.replaceChildren(...sources.filter((s) => /^https?:\/\//i.test(s.url)).map((s) => {
        const item = document.createElement('li');
        const link = document.createElement('a');
        link.href = s.url;
        link.textContent = s.title;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        const site = document.createElement('span');
        site.textContent = ` ${URL.parse?.(s.url)?.hostname ?? ''}`;
        item.append(link, site);
        return item;
    }));
}

function setBusy(busy) {
    $('chat-send').disabled = busy;
    $('chat-summarize').disabled = busy;
    $('chat-stop').hidden = !busy;
    $('chat-new').hidden = busy || !log.children.length;
}

// Calls onEvent for every line of JSON in the response as it comes in.
// Empty lines only keep the connection going.
async function readEvents(res, onEvent) {
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
    let rest = '';
    for (;;) {
        const { value, done } = await reader.read();
        if (done) return;
        const lines = (rest + value).split('\n');
        rest = lines.pop();
        for (const line of lines) if (line.trim()) onEvent(JSON.parse(line));
    }
}

// `shown` appears as the user's message. `asked` is what goes into the
// conversation for later questions, `draft` what returns to the box on failure.
async function run(url, payload, { shown, asked, draft }) {
    const question = addMessage('user', shown);
    const answer = addMessage('assistant', '');
    const abort = new AbortController();
    running = abort;
    setBusy(true);

    const used = model?.value;
    const started = Date.now();
    let status = 'Thinking';
    const render = () => {
        $('chat-status').textContent = `${status}… ${Math.floor((Date.now() - started) / 1000)}s`;
    };
    render();
    const timer = setInterval(render, 1000);

    let text = '';
    let end = null;
    let error = '';
    try {
        const res = await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ ...payload, model: used }),
            signal: abort.signal,
        });
        if (!res.ok) throw new Error(await errorMessage(res));
        await readEvents(res, (event) => {
            if (event.status) status = event.status;
            if (event.sources) showSources(answer.links, event.sources);
            if (event.reset) {
                status = 'Thinking';
                text = '';
                answer.body.textContent = '';
            }
            if (event.text) {
                // follow the text, unless the reader has scrolled up
                const atEnd = window.innerHeight + window.scrollY >= document.body.scrollHeight - 80;
                status = 'Writing';
                text += event.text;
                answer.body.replaceChildren(renderMarkdown(text));
                if (atEnd) window.scrollTo(0, document.body.scrollHeight);
            }
            if (event.error) error = event.error;
            if (event.done) end = event;
        });
        if (!end && !error) error = 'The connection was lost.';
    } catch (err) {
        if (!abort.signal.aborted) error = err.message || 'Something went wrong.';
    }
    clearInterval(timer);
    running = null;
    $('chat-status').textContent = '';

    const notes = [];
    if (error) notes.push(error);
    else if (!end) notes.push('Stopped.');
    if (end?.cut) notes.push('The answer reached its length limit.');
    if (end?.looped) notes.push('Stopped, because the model kept repeating itself.');
    if (end?.unread) notes.push('No page could be opened at that address, so this comes from a search.');
    if (end?.partial) notes.push('The text was too long, so this only covers the beginning.');
    if (end?.forgot) notes.push('The oldest messages no longer fit and were left out.');
    answer.note.textContent = notes.join(' ');
    answer.note.classList.toggle('error', Boolean(error));

    if (text.trim()) {
        messages.push({ role: 'user', content: asked }, { role: 'assistant', content: text });
    } else {
        if (!notes.length) answer.note.textContent = 'The model had no answer. Try asking differently.';
        if (draft && !input.value) {
            input.value = draft;
            question.box.remove();
        }
    }
    // for comparing them
    if (used) answer.note.textContent = `${used}. ${answer.note.textContent}`.trim();
    setBusy(false);
}

form.addEventListener('submit', (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (!text || running) return;
    if (web?.checked) {
        if (text.length > Number(form.dataset.maxQuestion)) {
            $('chat-status').textContent = `Questions for the web can have up to ${form.dataset.maxQuestion} characters.`;
            return;
        }
        input.value = '';
        run(form.dataset.search, { question: text }, { shown: text, asked: text, draft: text });
        return;
    }
    input.value = '';
    run(form.dataset.message, { messages: [...messages, { role: 'user', content: text }] },
        { shown: text, asked: text, draft: text });
});

$('chat-web-info')?.addEventListener('click', (e) => {
    const note = $('chat-web-note');
    note.hidden = !note.hidden;
    e.currentTarget.setAttribute('aria-expanded', String(!note.hidden));
});
if (web) web.checked = false; // some browsers restore it on reload

// the last choice, if it's still offered
const MODEL_KEY = 'homeserve-chat-model';
if (model) {
    const saved = localStorage.getItem(MODEL_KEY);
    const known = [...model.options].some((o) => o.value === saved);
    model.value = known ? saved : model.options[0].value;
    model.addEventListener('change', () => localStorage.setItem(MODEL_KEY, model.value));
}

input.addEventListener('keydown', (e) => {
    // isComposing: Enter also confirms a word in Japanese or Chinese input
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        form.requestSubmit();
    }
});

$('chat-summarize').addEventListener('click', () => {
    const text = input.value.trim();
    if (running) return;
    if (!text) {
        $('chat-status').textContent = 'Paste a text first.';
        input.focus();
        return;
    }
    input.value = '';
    const start = text.length > 300 ? `${text.slice(0, 300)}…` : text;
    run(form.dataset.summarize, { text },
        { shown: `Summarize this text:\n${start}`, asked: 'Summarize a text I gave you.', draft: text });
});

$('chat-stop').addEventListener('click', () => running?.abort());

$('chat-new').addEventListener('click', () => {
    messages = [];
    log.replaceChildren();
    $('chat-status').textContent = '';
    setBusy(false);
    input.focus();
});

// "Summarize" in the menu on the Files page leads here
const path = sessionStorage.getItem('homeserve-summarize');
if (path) {
    sessionStorage.removeItem('homeserve-summarize');
    const name = path.split('/').pop();
    run(form.dataset.summarize, { path },
        { shown: `Summarize ${name}`, asked: `Summarize the file ${name}.` });
}
