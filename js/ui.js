/**
 * DOM rendering helpers: table rows, pagination, sort indicators and hub dialog.
 * All data is inserted through textContent/createElement (never through HTML strings).
 */

import {
    formatBytes,
    isOnline,
    parseCount,
    parseGeneratedTimestamp,
    protocolLabel,
    safeEmailHref,
    safeHubHref,
    safeLinkUrl,
} from './hub-model.js';

function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) {
        node.className = className;
    }
    if (text !== undefined) {
        node.textContent = text;
    }
    return node;
}

function statusBadge(hub, small = false) {
    const online = isOnline(hub);
    const badge = element('span', `status-badge ${online ? 'status-online' : 'status-offline'}`);
    if (small) {
        badge.classList.add('status-badge-small');
    }
    badge.title = hub.status || (online ? 'Online' : 'Offline');
    const dot = element('span', null, online ? '●' : '○');
    dot.setAttribute('aria-hidden', 'true');
    const label = element('span', 'visually-hidden', online ? 'Online' : hub.status || 'Offline');
    badge.append(dot, label);
    return badge;
}

function externalLink(text, href) {
    if (!href) {
        return element('span', null, text);
    }
    const anchor = element('a', null, text);
    anchor.href = href;
    anchor.target = '_blank';
    anchor.rel = 'noopener';
    return anchor;
}

function addressCell(hub) {
    const wrapper = element('div', 'address-cell');
    wrapper.append(externalLink(hub.address, safeHubHref(hub.address)));
    const copy = element('button', 'outline copy-btn', 'Copy');
    copy.type = 'button';
    copy.dataset.copy = hub.address;
    copy.setAttribute('aria-label', `Copy ${hub.address}`);
    wrapper.append(copy);
    return wrapper;
}

export function createHubRow(hub, index) {
    const row = element('tr', 'hub-row');
    const nameCell = element('td');
    const button = element('button', 'hub-name-btn', hub.name || hub.address);
    button.type = 'button';
    button.dataset.index = String(index);
    nameCell.append(statusBadge(hub), button);
    row.append(
        nameCell,
        element('td', null, formatBytes(hub.shared)),
        element('td', null, hub.users.toLocaleString())
    );
    return row;
}

export function renderTable(tbody, hubs, startIndex) {
    tbody.replaceChildren(...hubs.map((hub, offset) => createHubRow(hub, startIndex + offset)));
}

export function renderEmptyTable(tbody, message) {
    const row = element('tr');
    const cell = element('td', 'empty-row', message);
    cell.colSpan = 3;
    row.append(cell);
    tbody.replaceChildren(row);
}

export function renderPagination(elements, page, totalPages) {
    if (totalPages <= 1) {
        elements.pagination.hidden = true;
        return;
    }
    elements.pagination.hidden = false;
    elements.pageInfo.textContent = `${page} / ${totalPages}`;
    elements.prevPage.disabled = page <= 1;
    elements.nextPage.disabled = page >= totalPages;
}

export function renderSortIndicators(table, sortKey, ascending) {
    for (const header of table.querySelectorAll('th[data-sort]')) {
        header.classList.remove('sort-asc', 'sort-desc');
        if (header.dataset.sort === sortKey) {
            header.classList.add(ascending ? 'sort-asc' : 'sort-desc');
            header.setAttribute('aria-sort', ascending ? 'ascending' : 'descending');
        } else {
            header.setAttribute('aria-sort', 'none');
        }
    }
}

const SECTIONS = [
    {
        title: 'Hub',
        fields: [
            { label: 'Address', render: addressCell, always: true },
            { label: 'Description', text: (hub) => hub.description },
            { label: 'Country', text: (hub) => hub.country },
            { label: 'Website', render: (hub) => externalLink(hub.website, safeLinkUrl(hub.website)) },
            { label: 'Email', render: (hub) => externalLink(hub.email, safeEmailHref(hub.email)) },
        ],
    },
    {
        title: 'Network',
        fields: [
            { label: 'Users', text: (hub) => hub.users.toLocaleString() },
            { label: 'Operators', text: (hub) => hub.operators },
            { label: 'Bots', text: (hub) => hub.bots },
            { label: 'Infected', text: (hub) => hub.infected },
        ],
    },
    {
        title: 'Sharing',
        fields: [
            { label: 'Shared', text: (hub) => formatBytes(hub.shared) },
            {
                label: 'Min share',
                text: (hub) => (hub.minshare ? formatBytes(parseCount(hub.minshare)) : ''),
            },
            { label: 'Min slots', text: (hub) => hub.minslots },
        ],
    },
    {
        title: 'Limits',
        fields: [
            { label: 'Max hubs', text: (hub) => hub.maxhubs },
            { label: 'Max users', text: (hub) => hub.maxusers },
            {
                label: 'Reliability',
                text: (hub) => (hub.reliability ? `${hub.reliability}%` : ''),
            },
            { label: 'Rating', text: (hub) => hub.rating },
        ],
    },
    {
        title: 'Technical',
        fields: [
            { label: 'Protocol', text: (hub) => protocolLabel(hub.address), always: true },
            { label: 'Encoding', text: (hub) => hub.encoding },
            { label: 'Software', text: (hub) => hub.software },
            { label: 'ASN', text: (hub) => hub.asn },
            { label: 'Failover', render: (hub) => externalLink(hub.failover, safeHubHref(hub.failover)) },
        ],
    },
];

export function renderHubDialog(titleElement, bodyElement, hub) {
    titleElement.replaceChildren(
        element('strong', null, hub.name || hub.address),
        statusBadge(hub, true)
    );

    const fragment = document.createDocumentFragment();
    for (const section of SECTIONS) {
        const sectionNode = element('section');
        sectionNode.append(element('h6', null, section.title));
        const list = element('dl');
        for (const field of section.fields) {
            const value = field.render ? field.render(hub) : field.text(hub);
            const isEmpty = value instanceof Node ? false : !value;
            if (isEmpty && !field.always) {
                continue;
            }
            list.append(element('dt', null, field.label));
            const definition = element('dd');
            if (value instanceof Node) {
                definition.append(value);
            } else {
                definition.textContent = value ?? '';
            }
            list.append(definition);
        }
        sectionNode.append(list);
        fragment.append(sectionNode);
    }
    bodyElement.replaceChildren(fragment);
}

export function renderLastUpdated(elementNode, generated) {
    const date = parseGeneratedTimestamp(generated);
    if (!date) {
        elementNode.hidden = true;
        return;
    }
    const formatter = new Intl.DateTimeFormat(undefined, {
        dateStyle: 'medium',
        timeStyle: 'short',
    });
    elementNode.textContent = `List updated: ${formatter.format(date)}`;
    elementNode.hidden = false;
}

export function afterAnimation(node, callback, fallbackMs = 300) {
    let finished = false;
    const finish = () => {
        if (finished) {
            return;
        }
        finished = true;
        node.removeEventListener('animationend', finish);
        callback();
    };
    node.addEventListener('animationend', finish);
    setTimeout(finish, fallbackMs);
}
