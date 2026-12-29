// Shows the Markdown that models write. Everything is built from elements and
// plain text, never HTML, because a document or web page can make a model write
// anything. For the same reason links aren't clickable and pictures aren't loaded:
// either could send something to a stranger's site.

const MD_INLINE = new RegExp([
    /\\([\\`*_{}[\]()#+\-.!~|>])/,                      // 1: escaped character
    /(`+)(?!`)(.+?)(?<!`)\2(?!`)/,                      // 2, 3: code
    /\*\*(?=\S)(.+?)(?<=\S)\*\*/,                       // 4: bold
    /(?<!\w)__(?=\S)(.+?)(?<=\S)__(?!\w)/,              // 5: bold
    /(?<![\w*])\*(?![\s*])([^*]+?)(?<!\s)\*(?![\w*])/,  // 6: italic
    /(?<!\w)_(?![\s_])([^_]+?)(?<!\s)_(?!\w)/,          // 7: italic
    /~~(?=\S)(.+?)(?<=\S)~~/,                           // 8: struck through
    /!?\[([^[\]]*)\]\(([^()\s]+)[^()]*\)/,              // 9, 10: link or picture
].map((r) => r.source).join('|'), 's');

function mdElement(tag, text) {
    const el = document.createElement(tag);
    if (text) mdInline(el, text);
    return el;
}

function mdInline(parent, text) {
    for (let m; (m = MD_INLINE.exec(text)); text = text.slice(m.index + m[0].length)) {
        parent.append(text.slice(0, m.index));
        if (m[1]) {
            parent.append(m[1]);
        } else if (m[3]) {
            const code = document.createElement('code');
            code.textContent = m[3].trim() || m[3];
            parent.append(code);
        } else if (m[10]) {
            mdInline(parent, m[9]);
            if (m[9] !== m[10]) parent.append(m[9] ? ` (${m[10]})` : m[10]);
        } else {
            const tag = m[4] || m[5] ? 'strong' : m[8] ? 's' : 'em';
            parent.append(mdElement(tag, m[4] || m[5] || m[6] || m[7] || m[8]));
        }
    }
    parent.append(text);
}

const mdCells = (line) => line.trim().replace(/^\||(?<!\\)\|$/g, '').split(/(?<!\\)\|/).map((c) => c.trim());

function renderMarkdown(text) {
    const out = document.createDocumentFragment();
    const lines = text.replace(/\r\n?/g, '\n').split('\n');
    let paragraph = [];
    let lists = []; // the open lists, outermost first: {indent, tag, el}

    const endParagraph = () => {
        if (paragraph.length) out.append(mdElement('p', paragraph.join('\n')));
        paragraph = [];
    };
    const block = (el) => {
        endParagraph();
        lists = [];
        out.append(el);
    };

    for (let i = 0; i < lines.length; i++) {
        const line = lines[i];
        let m;
        if ((m = /^\s*(`{3,}|~{3,})/.exec(line))) {
            const code = [];
            // without an end, it's still being written
            while (++i < lines.length && !lines[i].trim().startsWith(m[1])) code.push(lines[i]);
            const pre = document.createElement('pre');
            pre.textContent = code.join('\n');
            block(pre);
        } else if (!line.trim()) {
            endParagraph(); // a list may go on after an empty line
        } else if ((m = /^ {0,3}(#{1,6})\s+(.*?)\s*#*$/.exec(line))) {
            // the page has its own h1
            block(mdElement(`h${Math.min(m[1].length + 2, 6)}`, m[2]));
        } else if (/^ {0,3}([-*_])(\s*\1){2,}\s*$/.test(line)) {
            block(document.createElement('hr'));
        } else if ((m = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/.exec(line))) {
            endParagraph();
            const indent = m[1].replace(/\t/g, '    ').length;
            const tag = /\d/.test(m[2]) ? 'ol' : 'ul';
            while (lists.length && indent < lists.at(-1).indent) lists.pop();
            if (lists.length && indent < lists.at(-1).indent + 2 && lists.at(-1).tag !== tag) lists.pop();
            if (!lists.length || indent >= lists.at(-1).indent + 2) {
                const el = document.createElement(tag);
                if (tag === 'ol') el.start = parseInt(m[2], 10);
                (lists.at(-1)?.el.lastElementChild ?? out).append(el);
                lists.push({ indent, tag, el });
            }
            lists.at(-1).el.append(mdElement('li', m[3]));
        } else if (lists.length && /^\s{2,}/.test(line)) {
            const item = lists.at(-1).el.lastElementChild;
            item.append('\n');
            mdInline(item, line.trim());
        } else if (/^ {0,3}>/.test(line)) {
            const quote = [line];
            while (/^ {0,3}>/.test(lines[i + 1] ?? '')) quote.push(lines[++i]);
            block(mdElement('blockquote', quote.map((q) => q.replace(/^ {0,3}>\s?/, '')).join('\n')));
        } else if (line.includes('|') && /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/.test(lines[i + 1] ?? '')
                && mdCells(line).length === mdCells(lines[i + 1]).length) {
            const table = document.createElement('table');
            const row = (cells, tag) => {
                const tr = document.createElement('tr');
                tr.append(...cells.map((c) => mdElement(tag, c)));
                table.append(tr);
            };
            row(mdCells(line), 'th');
            i++;
            while ((lines[i + 1] ?? '').includes('|')) row(mdCells(lines[++i]), 'td');
            const frame = document.createElement('div');
            frame.className = 'md-table';
            frame.append(table);
            block(frame);
        } else {
            lists = [];
            paragraph.push(line.trim());
        }
    }
    endParagraph();
    return out;
}
