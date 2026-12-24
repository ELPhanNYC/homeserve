// Applies the saved color theme. Loaded without defer, ahead of the stylesheet,
// so the page never flashes the default theme first. Palettes live in style.css.

(() => {
    const KEY = 'homeserve-theme';
    const DEFAULT = 'midnight';
    const root = document.documentElement;

    // storage throws when the browser blocks site data; the theme then just
    // lasts until the page is closed
    function saved() {
        try { return localStorage.getItem(KEY) || DEFAULT; } catch { return DEFAULT; }
    }

    function apply(theme) {
        root.dataset.theme = theme;
        const select = document.getElementById('theme-select');
        if (select) select.value = theme;
        document.dispatchEvent(new Event('themechange'));
    }

    apply(saved());

    document.addEventListener('DOMContentLoaded', () => {
        const select = document.getElementById('theme-select');
        if (!select) return;
        select.value = root.dataset.theme;
        select.addEventListener('change', () => {
            try { localStorage.setItem(KEY, select.value); } catch { /* see saved() */ }
            apply(select.value);
        });
    });

    // keep other open tabs in step
    window.addEventListener('storage', (e) => {
        if (e.key === KEY) apply(e.newValue || DEFAULT);
    });
})();
