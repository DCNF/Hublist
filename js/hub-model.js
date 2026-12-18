/**
 * Pure hub list model: parsing, filtering, sorting, pagination and formatting.
 * No DOM access: shared by the browser UI and the Node test runner.
 */

export const PAGE_SIZE = 25;

const collator = new Intl.Collator('en', { sensitivity: 'base', numeric: true });

const HUB_SCHEMES = new Set(['dchub', 'dchubs', 'nmdc', 'nmdcs', 'adc', 'adcs']);

const PROTOCOL_LABELS = {
    adcs: 'ADCS',
    adc: 'ADC',
    dchubs: 'DCHUBS',
    dchub: 'DCHUB',
    nmdcs: 'NMDCS',
    nmdc: 'NMDC',
};

export function parseCount(value) {
    const parsed = Number.parseFloat(value);
    return Number.isFinite(parsed) ? Math.trunc(parsed) : 0;
}

export function normalizeSearch(value) {
    return String(value ?? '')
        .normalize('NFD')
        .replace(/\p{Diacritic}/gu, '')
        .toLowerCase()
        .trim();
}

export function hubFromAttributes(attributes) {
    const attr = (name) => String(attributes[name] ?? '').trim();
    const hub = {
        name: attr('Name'),
        address: attr('Address'),
        description: attr('Description'),
        users: parseCount(attr('Users')),
        country: attr('Country'),
        shared: parseCount(attr('Shared')),
        minshare: attr('Minshare'),
        minslots: attr('Minslots'),
        maxhubs: attr('Maxhubs'),
        maxusers: attr('Maxusers'),
        reliability: attr('Reliability'),
        rating: attr('Rating'),
        encoding: attr('Encoding'),
        software: attr('Software'),
        website: attr('Website'),
        email: attr('Email'),
        asn: attr('ASN'),
        operators: attr('Operators'),
        bots: attr('Bots'),
        infected: attr('Infected'),
        status: attr('Status'),
        failover: attr('Failover'),
    };
    hub.search = normalizeSearch(
        [hub.name, hub.address, hub.description, hub.country, hub.software, hub.encoding].join(' ')
    );
    return hub;
}

export function filterHubs(hubs, query) {
    const tokens = normalizeSearch(query).split(/\s+/).filter(Boolean);
    if (tokens.length === 0) {
        return hubs.slice();
    }
    return hubs.filter((hub) => tokens.every((token) => hub.search.includes(token)));
}

export function isOnline(hub) {
    return hub.status === 'Online';
}

export function sortHubs(hubs, key, ascending) {
    const list = hubs.slice();
    if (!key) {
        return list;
    }
    const direction = ascending ? 1 : -1;
    const numeric = key === 'users' || key === 'shared';
    list.sort((left, right) => {
        let order;
        if (numeric) {
            order = (Number(left[key]) || 0) - (Number(right[key]) || 0);
        } else {
            order = collator.compare(String(left[key] ?? ''), String(right[key] ?? ''));
        }
        if (order !== 0) {
            return order * direction;
        }
        return collator.compare(String(left.address), String(right.address));
    });
    return list;
}

export function paginate(hubs, page, pageSize = PAGE_SIZE) {
    const totalPages = Math.ceil(hubs.length / pageSize);
    if (totalPages === 0) {
        return { items: [], page: 1, totalPages: 0 };
    }
    const current = Math.min(Math.max(1, Math.trunc(Number(page)) || 1), totalPages);
    const start = (current - 1) * pageSize;
    return { items: hubs.slice(start, start + pageSize), page: current, totalPages };
}

export function formatBytes(bytes) {
    const value = Number(bytes) || 0;
    if (value <= 0) {
        return '0 B';
    }
    const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB'];
    let size = value;
    let unitIndex = 0;
    while (size >= 1024 && unitIndex < units.length - 1) {
        size /= 1024;
        unitIndex += 1;
    }
    return `${size.toFixed(unitIndex === 0 ? 0 : 1)} ${units[unitIndex]}`;
}

export function protocolLabel(address) {
    const scheme = String(address ?? '').split('://')[0].toLowerCase();
    return PROTOCOL_LABELS[scheme] ?? scheme.toUpperCase();
}

export function safeLinkUrl(value) {
    try {
        const url = new URL(String(value ?? '').trim());
        return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : null;
    } catch {
        return null;
    }
}

export function safeHubHref(value) {
    const text = String(value ?? '').trim();
    const separator = text.indexOf('://');
    if (separator <= 0) {
        return null;
    }
    const scheme = text.slice(0, separator).toLowerCase();
    return HUB_SCHEMES.has(scheme) ? text : null;
}

export function safeEmailHref(value) {
    const text = String(value ?? '').trim();
    if (!/^[^\s@<>"']+@[^\s@<>"']+$/.test(text)) {
        return null;
    }
    return `mailto:${text}`;
}

export function parseGeneratedTimestamp(raw) {
    const text = String(raw ?? '').trim();
    if (!text) {
        return null;
    }
    const date = new Date(`${text.replace(' ', 'T')}Z`);
    return Number.isNaN(date.getTime()) ? null : date;
}
