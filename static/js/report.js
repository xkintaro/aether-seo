/*
 * Report page behaviour: sorting, filtering, copy-to-clipboard, image
 * fallbacks and sidebar highlighting.
 *
 * Everything is wired through event delegation on data-* attributes instead of
 * inline on* handlers, so the page works under a strict Content-Security-Policy
 * (script-src 'self') and no value from the analyzed page ever ends up inside
 * JavaScript source code.
 */
(function () {
    'use strict';

    const CONFIG = {
        TOAST_DURATION: 2000,
        ANIMATION_DELAY: 10,
        FILTER_DEBOUNCE: 120,
        LOCALE: 'tr-TR'
    };

    const CLASSES = {
        ACTIVE: 'text-neon-cyan',
        INACTIVE: 'text-gray-400',
        SUCCESS: 'text-neon-green',
        ERROR: 'text-neon-red'
    };

    const ICONS = {
        SORT_DEFAULT: 'fa-solid fa-sort ml-1 opacity-50',
        SORT_ASC_TEXT: 'fa-solid fa-arrow-up-a-z ml-1',
        SORT_DESC_TEXT: 'fa-solid fa-arrow-down-z-a ml-1',
        SORT_ASC_NUM: 'fa-solid fa-arrow-up-1-9 ml-1',
        SORT_DESC_NUM: 'fa-solid fa-arrow-down-9-1 ml-1',
        CHECK: 'fa-solid fa-check',
        ERROR: 'fa-solid fa-xmark'
    };

    // One collator instead of String#localeCompare per comparison: much faster
    // when sorting thousands of links/images.
    const collator = new Intl.Collator(CONFIG.LOCALE);

    function getSortIcon(direction, type) {
        if (type === 'number') {
            return direction === 'asc' ? ICONS.SORT_ASC_NUM : ICONS.SORT_DESC_NUM;
        }
        return direction === 'asc' ? ICONS.SORT_ASC_TEXT : ICONS.SORT_DESC_TEXT;
    }

    function toKey(value, type) {
        if (type === 'number') {
            return parseFloat(value) || 0;
        }
        return String(value || '');
    }

    function sortEntries(entries, direction, type) {
        const sign = direction === 'asc' ? 1 : -1;
        if (type === 'number') {
            entries.sort((a, b) => sign * (a.key - b.key));
        } else {
            entries.sort((a, b) => sign * collator.compare(a.key, b.key));
        }
    }

    function nextDirection(el) {
        return el.getAttribute('data-dir') === 'asc' ? 'desc' : 'asc';
    }

    /* ---------- Sorting of div lists (links, sitemap, hreflang, assets, a11y) ---------- */

    function sortContainer(btn) {
        const container = document.getElementById(btn.dataset.sortTarget);
        if (!container) return;

        const type = btn.dataset.sortType || 'string';
        const attr = btn.dataset.sortAttr;
        // Only direct children are sortable items: nested <div>s inside an item
        // must never be pulled out of it.
        const selector = ':scope > ' + (btn.dataset.sortItem || 'div');
        const items = Array.from(container.querySelectorAll(selector)).filter(el => el.hasAttribute(attr));
        if (!items.length) return;

        const direction = nextDirection(btn);
        const toolbar = btn.closest('.sort-toolbar');
        if (toolbar) {
            toolbar.querySelectorAll('button[data-sort-target]').forEach(b => {
                if (b !== btn) {
                    b.removeAttribute('data-dir');
                    b.classList.remove(CLASSES.ACTIVE);
                    b.classList.add(CLASSES.INACTIVE);
                }
            });
        }
        btn.setAttribute('data-dir', direction);
        btn.classList.remove(CLASSES.INACTIVE);
        btn.classList.add(CLASSES.ACTIVE);
        const icon = btn.querySelector('i');
        if (icon) icon.className = getSortIcon(direction, type);

        const entries = items.map(el => ({ el, key: toKey(el.getAttribute(attr), type) }));
        sortEntries(entries, direction, type);

        const fragment = document.createDocumentFragment();
        entries.forEach(entry => fragment.appendChild(entry.el));
        container.appendChild(fragment);
    }

    /* ---------- Sorting of tables (images, videos) ---------- */

    function sortTable(th) {
        const table = th.closest('table');
        const tbody = table && table.tBodies[0];
        if (!tbody) return;

        const rows = Array.from(tbody.rows);
        if (!rows.length) return;

        const type = th.dataset.sortType || 'string';
        const colIndex = th.cellIndex;
        const direction = nextDirection(th);

        const headerRow = th.parentElement;
        if (headerRow) {
            Array.from(headerRow.cells).forEach(header => {
                if (header !== th && header.hasAttribute('data-sort-type')) {
                    header.removeAttribute('data-dir');
                    header.removeAttribute('aria-sort');
                    header.classList.remove(CLASSES.ACTIVE);
                    header.classList.add(CLASSES.INACTIVE);
                    const icon = header.querySelector('i');
                    if (icon) icon.className = ICONS.SORT_DEFAULT;
                }
            });
        }
        th.setAttribute('data-dir', direction);
        th.setAttribute('aria-sort', direction === 'asc' ? 'ascending' : 'descending');
        th.classList.remove(CLASSES.INACTIVE);
        th.classList.add(CLASSES.ACTIVE);
        const icon = th.querySelector('i');
        if (icon) icon.className = getSortIcon(direction, type);

        const entries = rows.map(row => {
            const cell = row.cells[colIndex];
            let value = '';
            if (cell) {
                value = cell.hasAttribute('data-value') ? cell.getAttribute('data-value') : cell.textContent.trim();
            }
            return { el: row, key: toKey(value, type) };
        });
        sortEntries(entries, direction, type);

        const fragment = document.createDocumentFragment();
        entries.forEach(entry => fragment.appendChild(entry.el));
        tbody.appendChild(fragment);
    }

    /* ---------- Filtering ---------- */

    // Lower-cased text of each item, computed once (the content never changes).
    const textCache = new WeakMap();

    function itemText(el) {
        let text = textCache.get(el);
        if (text === undefined) {
            text = el.textContent.toLowerCase();
            textCache.set(el, text);
        }
        return text;
    }

    function applyFilter(input) {
        const filterText = input.value.toLowerCase().trim();
        let items;
        if (input.dataset.filterTable) {
            const tbody = document.getElementById(input.dataset.filterTable);
            if (!tbody) return;
            items = Array.from(tbody.rows);
        } else {
            const container = document.getElementById(input.dataset.filterTarget);
            if (!container) return;
            items = Array.from(container.querySelectorAll(':scope > ' + (input.dataset.filterItem || 'div')));
        }
        items.forEach(item => {
            const display = !filterText || itemText(item).includes(filterText) ? '' : 'none';
            if (item.style.display !== display) item.style.display = display;
        });
    }

    const filterTimers = new WeakMap();

    function scheduleFilter(input) {
        clearTimeout(filterTimers.get(input));
        filterTimers.set(input, setTimeout(() => applyFilter(input), CONFIG.FILTER_DEBOUNCE));
    }

    /* ---------- Clipboard ---------- */

    let toastElement = null;

    function getToast() {
        if (!toastElement) {
            toastElement = document.createElement('div');
            toastElement.className = 'copy-toast fixed bottom-4 right-4 bg-neon-green/20 border border-neon-green text-neon-green px-4 py-2 rounded-lg text-sm font-bold shadow-lg transform translate-y-10 opacity-0 transition-all duration-300 z-50 flex items-center gap-2';
            toastElement.setAttribute('role', 'status');
            const icon = document.createElement('i');
            icon.className = 'fa-solid fa-check';
            toastElement.appendChild(icon);
            toastElement.appendChild(document.createTextNode(' Copied!'));
            document.body.appendChild(toastElement);
        }
        return toastElement;
    }

    function legacyCopy(text) {
        return new Promise((resolve, reject) => {
            const ta = document.createElement('textarea');
            ta.value = text;
            ta.setAttribute('readonly', '');
            ta.style.position = 'fixed';
            ta.style.top = '-1000px';
            document.body.appendChild(ta);
            ta.select();
            let ok = false;
            try {
                ok = document.execCommand('copy');
            } catch (e) {
                ok = false;
            }
            ta.remove();
            if (ok) {
                resolve();
            } else {
                reject(new Error('execCommand copy failed'));
            }
        });
    }

    function writeClipboard(text) {
        // navigator.clipboard only exists in secure contexts (https / localhost).
        if (navigator.clipboard && window.isSecureContext) {
            return navigator.clipboard.writeText(text).catch(() => legacyCopy(text));
        }
        return legacyCopy(text);
    }

    function copyToClipboard(text, btn) {
        const icon = btn.querySelector('i');
        if (btn.dataset.copyBusy) return;
        btn.dataset.copyBusy = '1';
        const originalClass = icon ? icon.className : '';

        writeClipboard(text)
            .then(() => {
                if (icon) {
                    icon.className = `${ICONS.CHECK} ${CLASSES.SUCCESS} text-sm scale-110 transition-transform`;
                    btn.classList.add(CLASSES.SUCCESS);
                    btn.classList.remove('text-gray-500');
                }
                const toast = getToast();
                setTimeout(() => toast.classList.remove('translate-y-10', 'opacity-0'), CONFIG.ANIMATION_DELAY);
                setTimeout(() => {
                    if (icon) {
                        icon.className = originalClass;
                        btn.classList.remove(CLASSES.SUCCESS);
                        btn.classList.add('text-gray-500');
                    }
                    toast.classList.add('translate-y-10', 'opacity-0');
                    delete btn.dataset.copyBusy;
                }, CONFIG.TOAST_DURATION);
            })
            .catch(err => {
                console.error('[Clipboard] Copy failed:', err);
                if (icon) icon.className = `${ICONS.ERROR} ${CLASSES.ERROR}`;
                setTimeout(() => {
                    if (icon) icon.className = originalClass;
                    delete btn.dataset.copyBusy;
                }, CONFIG.TOAST_DURATION);
            });
    }

    /* ---------- Broken image fallbacks (replaces inline onerror=) ---------- */

    function applyImageFallback(img) {
        if (img.dataset.fallbackDone) return;
        img.dataset.fallbackDone = '1';
        img.style.display = 'none';
        const placeholder = img.nextElementSibling;
        if (placeholder) {
            placeholder.classList.remove('hidden');
        }
    }

    document.addEventListener('error', (e) => {
        const target = e.target;
        if (target && target.tagName === 'IMG' && target.hasAttribute('data-fallback')) {
            applyImageFallback(target);
        }
    }, true);

    /* ---------- Delegated events ---------- */

    document.addEventListener('click', (e) => {
        const copyBtn = e.target.closest('[data-copy]');
        if (copyBtn) {
            e.preventDefault();
            copyToClipboard(copyBtn.getAttribute('data-copy'), copyBtn);
            return;
        }
        const sortBtn = e.target.closest('button[data-sort-target]');
        if (sortBtn) {
            sortContainer(sortBtn);
            return;
        }
        const th = e.target.closest('th[data-sort-type]');
        if (th) {
            sortTable(th);
        }
    });

    document.addEventListener('keydown', (e) => {
        if (e.key !== 'Enter' && e.key !== ' ') return;
        const th = e.target.closest && e.target.closest('th[data-sort-type]');
        if (th) {
            e.preventDefault();
            sortTable(th);
        }
    });

    document.addEventListener('input', (e) => {
        const input = e.target;
        if (input.matches && input.matches('input[data-filter-target], input[data-filter-table]')) {
            scheduleFilter(input);
        }
    });

    /* ---------- Init ---------- */

    function init() {
        // Images that failed before this (deferred) script was attached.
        document.querySelectorAll('img[data-fallback]').forEach(img => {
            if (img.complete && img.currentSrc && img.naturalWidth === 0) {
                applyImageFallback(img);
            }
        });

        const navLinks = Array.from(document.querySelectorAll('#reportSidebar a'));
        navLinks.forEach(link => {
            link.addEventListener('click', (e) => {
                const id = (link.getAttribute('href') || '').slice(1);
                const targetSection = id && document.getElementById(id);
                if (targetSection) {
                    e.preventDefault();
                    targetSection.scrollIntoView({ behavior: 'smooth' });
                }
            });
        });

        if (!navLinks.length || !('IntersectionObserver' in window)) return;

        const linkById = new Map();
        navLinks.forEach(link => linkById.set((link.getAttribute('href') || '').slice(1), link));
        let activeLink = null;

        function setActive(link) {
            if (link === activeLink) return;
            if (activeLink) {
                activeLink.classList.remove('bg-white/5', 'text-neon-cyan');
                activeLink.classList.add('text-gray-400');
                activeLink.removeAttribute('aria-current');
                const prevIcon = activeLink.querySelector('span');
                if (prevIcon) {
                    prevIcon.classList.remove('bg-neon-cyan/10', 'text-neon-cyan');
                    prevIcon.classList.add('bg-white/5');
                }
            }
            activeLink = link;
            link.classList.remove('text-gray-400');
            link.classList.add('bg-white/5', 'text-neon-cyan');
            link.setAttribute('aria-current', 'true');
            const iconBlock = link.querySelector('span');
            if (iconBlock) {
                iconBlock.classList.remove('bg-white/5');
                iconBlock.classList.add('bg-neon-cyan/10', 'text-neon-cyan');
            }
        }

        const observer = new IntersectionObserver((entries) => {
            entries.forEach(entry => {
                if (entry.isIntersecting) {
                    const link = linkById.get(entry.target.id);
                    if (link) setActive(link);
                }
            });
        }, { root: null, rootMargin: '-10% 0px -80% 0px', threshold: 0 });

        linkById.forEach((link, id) => {
            const section = document.getElementById(id);
            if (section) observer.observe(section);
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
