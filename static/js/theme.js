// Applies the saved style and color theme. Loaded without defer, ahead of the
// stylesheets, so the page never flashes the defaults first. Palettes live in
// style.css, styles in styles.css.

(() => {
    const STYLE_KEY = 'homeserve-style';
    const THEME_KEY = 'homeserve-theme';
    // every style, with the color theme it starts out with
    const STYLES = {
        modern: 'midnight',
        retro: 'classic',
        terminal: 'phosphor',
        pixel: 'arcade',
        brutalist: 'pop',
    };
    const root = document.documentElement;

    // storage throws when the browser blocks site data; choices then just
    // last until the page is closed
    const unsaved = {};

    function load(key) {
        try { return localStorage.getItem(key) || unsaved[key]; } catch { return unsaved[key]; }
    }

    function save(key, value) {
        unsaved[key] = value;
        try { localStorage.setItem(key, value); } catch { /* see above */ }
    }

    function currentStyle() {
        const style = load(STYLE_KEY);
        return Object.hasOwn(STYLES, style) ? style : 'modern';
    }

    // each style remembers its own color theme, so trying one out doesn't
    // lose the colors picked for another
    function themeKey(style) {
        return style === 'modern' ? THEME_KEY : `${THEME_KEY}-${style}`;
    }

    function apply() {
        const style = currentStyle();
        const theme = load(themeKey(style)) || STYLES[style];
        // modern is plain style.css: no attribute, so [data-style] means "any other"
        if (style === 'modern') delete root.dataset.style;
        else root.dataset.style = style;
        root.dataset.theme = theme;

        const styleSelect = document.getElementById('style-select');
        const themeSelect = document.getElementById('theme-select');
        if (styleSelect) styleSelect.value = style;
        if (themeSelect) themeSelect.value = theme;
        document.dispatchEvent(new Event('themechange'));
    }

    apply();

    document.addEventListener('DOMContentLoaded', () => {
        const styleSelect = document.getElementById('style-select');
        const themeSelect = document.getElementById('theme-select');
        if (!styleSelect || !themeSelect) return;
        styleSelect.addEventListener('change', () => {
            save(STYLE_KEY, styleSelect.value);
            apply();
        });
        themeSelect.addEventListener('change', () => {
            save(themeKey(currentStyle()), themeSelect.value);
            apply();
        });
        apply();
    });

    // keep other open tabs in step; the key is null when storage is cleared
    window.addEventListener('storage', (e) => {
        if (e.key === null || e.key === STYLE_KEY || e.key.startsWith(THEME_KEY)) apply();
    });
})();
