/**
 * Composition root: application state, event wiring and rendering.
 */

import { PAGE_SIZE, filterHubs, paginate, sortHubs } from './hub-model.js';
import { loadHubs } from './hublist-api.js';
import {
    afterAnimation,
    renderEmptyTable,
    renderHubDialog,
    renderLastUpdated,
    renderPagination,
    renderSortIndicators,
    renderTable,
} from './ui.js';

const XML_URL = 'hublist.xml';

const dom = {
    hubSection: document.getElementById('hubSection'),
    searchInput: document.getElementById('searchInput'),
    hubCount: document.getElementById('hubCount'),
    loading: document.getElementById('loading'),
    error: document.getElementById('error'),
    errorMessage: document.getElementById('errorMessage'),
    retryButton: document.getElementById('retryButton'),
    pagination: document.getElementById('pagination'),
    prevPage: document.getElementById('prevPage'),
    nextPage: document.getElementById('nextPage'),
    pageInfo: document.getElementById('pageInfo'),
    hubModal: document.getElementById('hubModal'),
    modalTitle: document.getElementById('modalTitle'),
    modalBody: document.getElementById('modalBody'),
    hubTable: document.getElementById('hubTable'),
    hubTableBody: document.getElementById('hubTableBody'),
    lastUpdated: document.getElementById('lastUpdated'),
};

const state = {
    hubs: [],
    filtered: [],
    page: 1,
    sortKey: null,
    sortAsc: true,
    lastTrigger: null,
};

function prefersReducedMotion() {
    return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

function debounce(fn, delay) {
    let timer;
    return (...args) => {
        clearTimeout(timer);
        timer = setTimeout(() => fn(...args), delay);
    };
}

function sortCurrent() {
    state.filtered = sortHubs(state.filtered, state.sortKey, state.sortAsc);
}

function applyFilter() {
    state.filtered = filterHubs(state.hubs, dom.searchInput.value);
    state.page = 1;
    sortCurrent();
}

function render() {
    const { items, page, totalPages } = paginate(state.filtered, state.page, PAGE_SIZE);
    state.page = page;
    renderSortIndicators(dom.hubTable, state.sortKey, state.sortAsc);
    if (items.length === 0) {
        renderEmptyTable(
            dom.hubTableBody,
            state.hubs.length === 0 ? 'No hubs loaded' : 'No hubs found'
        );
    } else {
        renderTable(dom.hubTableBody, items, (page - 1) * PAGE_SIZE);
    }
    renderPagination(dom, page, totalPages);
    dom.hubCount.textContent =
        state.filtered.length === state.hubs.length
            ? `${state.hubs.length} hubs`
            : `${state.filtered.length} of ${state.hubs.length} hubs`;
    dom.hubSection.setAttribute('aria-busy', 'false');
}

async function refresh() {
    dom.loading.hidden = false;
    dom.error.hidden = true;
    dom.hubSection.setAttribute('aria-busy', 'true');
    try {
        const { hubs, generated } = await loadHubs(XML_URL);
        state.hubs = hubs;
        renderLastUpdated(dom.lastUpdated, generated);
        applyFilter();
        dom.loading.hidden = true;
        render();
    } catch (error) {
        dom.loading.hidden = true;
        dom.hubSection.setAttribute('aria-busy', 'false');
        renderEmptyTable(dom.hubTableBody, 'Hub list unavailable');
        dom.errorMessage.textContent = `Failed to load hub list: ${error.message}`;
        dom.error.hidden = false;
    }
}

function onSort(key) {
    if (state.sortKey === key) {
        state.sortAsc = !state.sortAsc;
    } else {
        state.sortKey = key;
        state.sortAsc = true;
    }
    sortCurrent();
    state.page = 1;
    render();
}

function goToPage(page) {
    state.page = page;
    render();
    dom.hubTable.scrollIntoView({
        behavior: prefersReducedMotion() ? 'auto' : 'smooth',
        block: 'start',
    });
}

function openHub(hub, trigger) {
    state.lastTrigger = trigger;
    renderHubDialog(dom.modalTitle, dom.modalBody, hub);
    dom.hubModal.showModal();
    document.documentElement.classList.add('modal-is-open', 'modal-is-opening');
    afterAnimation(dom.hubModal, () =>
        document.documentElement.classList.remove('modal-is-opening')
    );
}

function closeModal() {
    if (!dom.hubModal.open) {
        return;
    }
    if (prefersReducedMotion()) {
        dom.hubModal.close();
        return;
    }
    document.documentElement.classList.add('modal-is-closing');
    afterAnimation(dom.hubModal, () => dom.hubModal.close());
}

async function copyText(button) {
    const text = button.dataset.copy ?? '';
    let copied = true;
    try {
        await navigator.clipboard.writeText(text);
    } catch {
        const input = document.createElement('textarea');
        input.value = text;
        input.setAttribute('readonly', '');
        input.className = 'visually-hidden';
        document.body.append(input);
        input.select();
        copied = Boolean(document.execCommand?.('copy'));
        input.remove();
    }
    if (!copied) {
        return;
    }
    const original = button.textContent;
    button.textContent = 'Copied!';
    setTimeout(() => {
        button.textContent = original;
    }, 2000);
}

function bindEvents() {
    dom.searchInput.addEventListener(
        'input',
        debounce(() => {
            applyFilter();
            render();
        }, 200)
    );
    dom.prevPage.addEventListener('click', () => goToPage(state.page - 1));
    dom.nextPage.addEventListener('click', () => goToPage(state.page + 1));
    dom.retryButton.addEventListener('click', () => refresh());

    dom.hubTable.querySelector('thead').addEventListener('click', (event) => {
        const header = event.target.closest('th[data-sort]');
        if (header) {
            onSort(header.dataset.sort);
        }
    });

    dom.hubTableBody.addEventListener('click', (event) => {
        const button = event.target.closest('button.hub-name-btn');
        if (!button) {
            return;
        }
        const hub = state.filtered[Number(button.dataset.index)];
        if (hub) {
            openHub(hub, button);
        }
    });

    document.addEventListener('click', (event) => {
        const button = event.target.closest('[data-copy]');
        if (button) {
            copyText(button);
        }
        if (event.target.closest('[data-action="close-modal"]')) {
            closeModal();
        }
    });

    dom.hubModal.addEventListener('click', (event) => {
        if (event.target === dom.hubModal) {
            closeModal();
        }
    });
    dom.hubModal.addEventListener('cancel', (event) => {
        event.preventDefault();
        closeModal();
    });
    dom.hubModal.addEventListener('close', () => {
        document.documentElement.classList.remove(
            'modal-is-open',
            'modal-is-opening',
            'modal-is-closing'
        );
        if (state.lastTrigger instanceof HTMLElement) {
            state.lastTrigger.focus();
        }
        state.lastTrigger = null;
    });
}

function init() {
    bindEvents();
    refresh();
}

init();
