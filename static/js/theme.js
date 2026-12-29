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

    // the logo (static/assets/homeserve-logo.png) redrawn in a theme's colors
    function logoSvg(bg, left, right, tail) {
        const gradient = (id, x1, x2, from, to) =>
            `<linearGradient id="${id}" gradientUnits="userSpaceOnUse" x1="${x1}" x2="${x2}" y1="0" y2="0">` +
            `<stop stop-color="${from}"/><stop offset="1" stop-color="${to}"/></linearGradient>`;
        return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="104 98 1050 1050">' +
            gradient('house', 315, 937, left, right) +
            gradient('ring', 200, 1078, tail, right) +
            `<rect x="104" y="98" width="1050" height="1050" rx="270" fill="${bg}"/>` +
            '<g fill="none" stroke="url(#house)" stroke-width="60" stroke-linecap="round" stroke-linejoin="round">' +
            '<path d="M344 543 627 337 908 549"/>' +
            '<path d="M387 530V820a68 68 0 0 0 68 68H800a68 68 0 0 0 68-68V530"/></g>' +
            '<path fill="url(#house)" d="M803 341h70a16 16 0 0 1 16 16v170L787 450v-93a16 16 0 0 1 16-16z' +
            'M523 538h90v90h-90zM642 538h90v90h-90zM523 653h90v90h-90zM642 653h90v90h-90z"/>' +
            // outlined in the background color, to stand clear of the house
            `<path fill="url(#ring)" stroke="${bg}" stroke-width="40" paint-order="stroke" ` +
            'd="M898 455C1010 440 1078 480 1078 542 1078 680 800 860 365 860 250 860 200 820 200 773 ' +
            '200 710 270 640 352 606 290 650 250 690 250 745 250 800 310 824 410 824 ' +
            '700 824 1018 680 1018 535 1018 490 980 460 898 455z"/></svg>';
    }

    // the tab icon follows the theme; midnight has the original logo's colors
    const icon = document.querySelector('link[rel="icon"]');
    const originalIcon = icon?.href;

    function updateIcon() {
        if (!icon) return;
        let href = originalIcon;
        if (root.dataset.theme !== 'midnight') {
            const css = getComputedStyle(root);
            const colors = ['--bg', '--accent', '--accent2', '--accent3']
                .map((name) => css.getPropertyValue(name).trim());
            // the stylesheets aren't in yet; the load listener below tries again
            if (colors.includes('')) return;
            href = `data:image/svg+xml,${encodeURIComponent(logoSvg(...colors))}`;
        }
        if (icon.href !== href) icon.href = href;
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
        updateIcon();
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

    window.addEventListener('load', updateIcon);

    // keep other open tabs in step; the key is null when storage is cleared
    window.addEventListener('storage', (e) => {
        if (e.key === null || e.key === STYLE_KEY || e.key.startsWith(THEME_KEY)) apply();
    });
})();
