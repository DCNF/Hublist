import test from 'node:test';
import assert from 'node:assert/strict';

import {
    PAGE_SIZE,
    filterHubs,
    formatBytes,
    hubFromAttributes,
    isOnline,
    normalizeSearch,
    paginate,
    parseCount,
    parseGeneratedTimestamp,
    protocolLabel,
    safeEmailHref,
    safeHubHref,
    safeLinkUrl,
    sortHubs,
} from '../../js/hub-model.js';

function makeHub(overrides = {}) {
    return hubFromAttributes({
        Address: 'dchub://hub.example:411',
        Name: 'Hub',
        Status: 'Online',
        Encoding: 'UTF-8',
        ...overrides,
    });
}

test('hubFromAttributes maps, trims and parses attributes', () => {
    const hub = hubFromAttributes({
        Address: ' dchub://hub.example:411 ',
        Name: ' Café Hub ',
        Description: 'Desc',
        Users: '61',
        Country: 'France',
        Shared: '8465395216460.000000',
        MinShare: '0',
        Minshare: '1024',
        Encoding: 'CP1252',
        Software: 'Verlihub',
        Status: 'Online',
        Failover: 'dchub://backup.example:411',
    });
    assert.equal(hub.address, 'dchub://hub.example:411');
    assert.equal(hub.name, 'Café Hub');
    assert.equal(hub.users, 61);
    assert.equal(hub.shared, 8465395216460);
    assert.equal(hub.minshare, '1024');
    assert.equal(hub.failover, 'dchub://backup.example:411');
    assert.equal(hub.status, 'Online');
});

test('hubFromAttributes defaults missing or invalid values', () => {
    const hub = hubFromAttributes({});
    assert.equal(hub.name, '');
    assert.equal(hub.address, '');
    assert.equal(hub.users, 0);
    assert.equal(hub.shared, 0);
    assert.equal(hub.status, '');
    assert.equal(hub.search, '');
    assert.equal(parseCount('abc'), 0);
    assert.equal(parseCount(undefined), 0);
});

test('normalizeSearch strips diacritics and case', () => {
    assert.equal(normalizeSearch('  Café   ÉTÉ '), 'cafe   ete');
});

test('filterHubs matches multiple tokens case and diacritic insensitively', () => {
    const hubs = [
        makeHub({ Name: 'Café Central', Country: 'France' }),
        makeHub({ Name: 'Anime Hub', Description: 'Été', Country: 'Japan' }),
        makeHub({ Name: 'Other', Address: 'adcs://anime.example:411' }),
    ];
    assert.equal(filterHubs(hubs, '').length, 3);
    assert.notEqual(filterHubs(hubs, ''), hubs);
    assert.deepEqual(
        filterHubs(hubs, 'cafe france').map((hub) => hub.name),
        ['Café Central']
    );
    assert.deepEqual(
        filterHubs(hubs, 'ete').map((hub) => hub.name),
        ['Anime Hub']
    );
    assert.deepEqual(
        filterHubs(hubs, 'ANIME').map((hub) => hub.name),
        ['Anime Hub', 'Other']
    );
    assert.deepEqual(filterHubs(hubs, 'nomatch'), []);
});

test('isOnline only accepts the canonical Online status', () => {
    assert.equal(isOnline(makeHub({ Status: 'Online' })), true);
    assert.equal(isOnline(makeHub({ Status: 'Offline' })), false);
    assert.equal(isOnline(makeHub({ Status: 'Error' })), false);
    assert.equal(isOnline(makeHub({ Status: '' })), false);
});

test('sortHubs sorts numerically and alphabetically without mutating input', () => {
    const hubs = [
        makeHub({ Name: 'beta', Users: '5', Shared: '300' }),
        makeHub({ Name: 'Alpha', Users: '20', Shared: '100' }),
        makeHub({ Name: 'Éclair', Users: '5', Shared: '200' }),
    ];
    const originalOrder = hubs.map((hub) => hub.name);

    assert.deepEqual(
        sortHubs(hubs, 'users', false).map((hub) => hub.name),
        ['Alpha', 'beta', 'Éclair']
    );
    assert.deepEqual(
        sortHubs(hubs, 'shared', true).map((hub) => hub.name),
        ['Alpha', 'Éclair', 'beta']
    );
    assert.deepEqual(
        sortHubs(hubs, 'name', true).map((hub) => hub.name),
        ['Alpha', 'beta', 'Éclair']
    );
    assert.deepEqual(hubs.map((hub) => hub.name), originalOrder, 'input must not be mutated');
    assert.deepEqual(
        sortHubs(hubs, null, true).map((hub) => hub.name),
        originalOrder
    );
});

test('sortHubs breaks ties by address', () => {
    const hubs = [
        makeHub({ Name: 'Same', Address: 'dchub://b.example:411' }),
        makeHub({ Name: 'Same', Address: 'dchub://a.example:411' }),
    ];
    assert.deepEqual(
        sortHubs(hubs, 'name', true).map((hub) => hub.address),
        ['dchub://a.example:411', 'dchub://b.example:411']
    );
});

test('paginate clamps pages and handles empty lists', () => {
    assert.equal(PAGE_SIZE, 25);
    const empty = paginate([], 1);
    assert.deepEqual(empty, { items: [], page: 1, totalPages: 0 });

    const hubs = Array.from({ length: 60 }, (_, index) => index);
    assert.deepEqual(paginate(hubs, 1), { items: hubs.slice(0, 25), page: 1, totalPages: 3 });
    assert.equal(paginate(hubs, 0).page, 1);
    assert.equal(paginate(hubs, -4).page, 1);
    assert.equal(paginate(hubs, 99).page, 3);
    assert.equal(paginate(hubs, 'abc').page, 1);
    assert.deepEqual(paginate(hubs, 3).items, hubs.slice(50));
});

test('formatBytes uses binary units', () => {
    assert.equal(formatBytes(0), '0 B');
    assert.equal(formatBytes(''), '0 B');
    assert.equal(formatBytes(512), '512 B');
    assert.equal(formatBytes(1024), '1.0 KiB');
    assert.equal(formatBytes(1536), '1.5 KiB');
    assert.equal(formatBytes(1048576), '1.0 MiB');
    assert.equal(formatBytes(1099511627776), '1.0 TiB');
    assert.equal(formatBytes(243077099736258), '221.1 TiB');
});

test('protocolLabel maps known schemes', () => {
    assert.equal(protocolLabel('adcs://hub:411?kp=x'), 'ADCS');
    assert.equal(protocolLabel('dchub://hub:411'), 'DCHUB');
    assert.equal(protocolLabel('nmdcs://hub:411'), 'NMDCS');
    assert.equal(protocolLabel('weird://hub:411'), 'WEIRD');
    assert.equal(protocolLabel(''), '');
});

test('safe URL helpers enforce scheme allowlists', () => {
    assert.equal(safeLinkUrl('https://example.com/hub'), 'https://example.com/hub');
    assert.equal(safeLinkUrl('http://example.com'), 'http://example.com/');
    assert.equal(safeLinkUrl('javascript:alert(1)'), null);
    assert.equal(safeLinkUrl('data:text/html,<script>'), null);
    assert.equal(safeLinkUrl('not a url'), null);
    assert.equal(safeLinkUrl(''), null);

    assert.equal(safeHubHref('adcs://hub.example:411?kp=SHA256/AbC'), 'adcs://hub.example:411?kp=SHA256/AbC');
    assert.equal(safeHubHref('dchub://hub.example:411'), 'dchub://hub.example:411');
    assert.equal(safeHubHref('javascript://hub.example:411'), null);
    assert.equal(safeHubHref('http://hub.example:411'), null);
    assert.equal(safeHubHref('hub.example:411'), null);
    assert.equal(safeHubHref(''), null);

    assert.equal(safeEmailHref('admin@example.com'), 'mailto:admin@example.com');
    assert.equal(safeEmailHref('bad email@example.com'), null);
    assert.equal(safeEmailHref('javascript:alert(1)'), null);
    assert.equal(safeEmailHref(''), null);
});

test('parseGeneratedTimestamp reads UTC timestamps', () => {
    const date = parseGeneratedTimestamp('2026-12-18 12:00:00');
    assert.ok(date instanceof Date);
    assert.equal(date.getTime(), Date.UTC(2026, 11, 18, 12, 0, 0));
    assert.equal(parseGeneratedTimestamp(''), null);
    assert.equal(parseGeneratedTimestamp('  '), null);
    assert.equal(parseGeneratedTimestamp(undefined), null);
    assert.equal(parseGeneratedTimestamp('not-a-date'), null);
});
