// Kanban board. The server decides the order and what's archived; after every
// change the page loads the cards again.

const $ = (id) => document.getElementById(id);
const cardsUrl = $('board').dataset.cards;
const columns = [...document.querySelectorAll('.board-column')];

let loadId = 0;
let dragged = null;  // the card element being dragged
let editing = null;  // the card open in the dialog, or null for a new one

async function send(method, url, body) {
    const res = await fetch(url, {
        method,
        headers: { 'Content-Type': 'application/json' },
        body: body && JSON.stringify(body),
    });
    if (!res.ok) throw new Error(await errorMessage(res));
}

function setStatus(text) {
    $('board-status').textContent = text;
    $('board-status').classList.toggle('error', Boolean(text));
}

// ---------- showing the cards ----------

function cardNode(card) {
    const node = document.createElement('div');
    node.className = 'board-card';
    node.classList.toggle('archived', card.archived);
    node.dataset.id = card.id;
    node.draggable = true;
    // not a <button>: Firefox can't drag those
    node.tabIndex = 0;
    node.setAttribute('role', 'button');
    node.append(card.title);

    const addLine = (text) => {
        const line = document.createElement('p');
        line.textContent = text;
        node.append(line);
    };
    if (card.notes) addLine(card.notes);
    if (card.completed) {
        const date = new Date(card.completed * 1000).toLocaleDateString([], { dateStyle: 'medium' });
        addLine(`${card.archived ? 'Archived, completed' : 'Completed'} ${date}`);
    }

    node.addEventListener('click', () => openDialog(card, card.column));
    node.addEventListener('keydown', (e) => {
        if (e.key !== 'Enter' && e.key !== ' ') return;
        e.preventDefault();
        openDialog(card, card.column);
    });
    node.addEventListener('dragstart', (e) => {
        dragged = node;
        e.dataTransfer.effectAllowed = 'move';
        e.dataTransfer.setData('text/plain', card.title);
        node.classList.add('dragging');
    });
    node.addEventListener('dragend', () => {
        node.classList.remove('dragging');
        if (!dragged) return;
        // let go outside the columns: put it back
        endDrag();
        load();
    });
    return node;
}

function render({ cards, archived }) {
    const focused = document.activeElement.closest('.board-card')?.dataset.id;
    for (const column of columns) {
        const own = cards.filter((card) => card.column === column.dataset.column);
        column.querySelector('.board-cards').replaceChildren(...own.map(cardNode));
        column.querySelector('.count').textContent = own.length;
    }
    $('archived-label').textContent = `Show archived (${archived})`;
    if (focused) document.querySelector(`.board-card[data-id="${focused}"]`)?.focus();
}

async function load() {
    const id = ++loadId;
    try {
        const res = await fetch(`${cardsUrl}${$('show-archived').checked ? '?archived=1' : ''}`);
        if (!res.ok) throw new Error(await errorMessage(res));
        const data = await res.json();
        // an older answer, or one that would pull the card from under the mouse
        if (id !== loadId || dragged) return;
        render(data);
        return true;
    } catch (err) {
        if (id === loadId) setStatus(`Couldn't load the board: ${err.message}`);
    }
}

async function refresh() {
    if (await load()) setStatus('');
}

// ---------- dragging ----------

function endDrag() {
    dragged = null;
    columns.forEach((column) => column.classList.remove('over'));
}

for (const column of columns) {
    const list = column.querySelector('.board-cards');

    column.addEventListener('dragover', (e) => {
        if (!dragged) return;
        e.preventDefault();
        columns.forEach((c) => c.classList.toggle('over', c === column));
        const next = [...list.children].find((node) => {
            const box = node.getBoundingClientRect();
            return node !== dragged && e.clientY < box.top + box.height / 2;
        }) || null;
        // moving it only when needed keeps the page from flickering
        if (dragged.parentElement !== list || dragged.nextElementSibling !== next) {
            list.insertBefore(dragged, next);
        }
    });

    column.addEventListener('drop', async (e) => {
        if (!dragged) return;
        e.preventDefault();
        const { id } = dragged.dataset;
        const before = dragged.nextElementSibling?.dataset.id;
        endDrag();
        let problem = '';
        try {
            await send('PUT', `${cardsUrl}/${id}/move`, { column: column.dataset.column, before });
        } catch (err) {
            problem = `Couldn't move the card: ${err.message}`;
        }
        if (await load()) setStatus(problem);
    });

    column.querySelector('.board-add').addEventListener('click', () => openDialog(null, column.dataset.column));
}

// ---------- adding and editing ----------

function openDialog(card, column) {
    editing = card;
    $('card-heading').textContent = card ? 'Edit card' : 'New card';
    $('card-title').value = card ? card.title : '';
    $('card-notes').value = card ? card.notes : '';
    $('card-column').value = column;
    $('card-delete').hidden = !card;
    $('card-error').textContent = '';
    $('card-dialog').showModal();
}

// Runs a change from the dialog, which stays open if it fails
async function submit(method, url, body) {
    const buttons = [$('card-save'), $('card-delete')];
    buttons.forEach((button) => { button.disabled = true; });
    try {
        await send(method, url, body);
        $('card-dialog').close();
        await refresh();
    } catch (err) {
        $('card-error').textContent = err.message;
    } finally {
        buttons.forEach((button) => { button.disabled = false; });
    }
}

$('card-form').addEventListener('submit', (e) => {
    e.preventDefault();
    submit(editing ? 'PUT' : 'POST', editing ? `${cardsUrl}/${editing.id}` : cardsUrl, {
        title: $('card-title').value,
        notes: $('card-notes').value,
        column: $('card-column').value,
    });
});

$('card-delete').addEventListener('click', () => {
    if (confirm(`Delete "${editing.title}"? This can't be undone.`)) submit('DELETE', `${cardsUrl}/${editing.id}`);
});

$('card-cancel').addEventListener('click', () => $('card-dialog').close());

$('show-archived').addEventListener('change', refresh);
// someone else may have changed the board, or a card's 3 days may be over
document.addEventListener('visibilitychange', () => {
    if (!document.hidden) refresh();
});

refresh();
