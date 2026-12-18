import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const html = readFileSync(join(root, 'index.html'), 'utf8');
const jsDir = join(root, 'js');
const jsSources = Object.fromEntries(
    readdirSync(jsDir)
        .filter((name) => name.endsWith('.js'))
        .map((name) => [name, readFileSync(join(jsDir, name), 'utf8')])
);

test('index.html declares a strict CSP before stylesheets and scripts', () => {
    const csp = html.match(/<meta http-equiv="Content-Security-Policy" content="([^"]+)">/);
    assert.ok(csp, 'CSP meta tag is present');
    assert.match(csp[1], /default-src 'self'/);
    assert.match(csp[1], /script-src 'self'/);
    assert.match(csp[1], /style-src 'self'/);
    assert.doesNotMatch(csp[1], /unsafe-inline/);
    assert.ok(html.indexOf(csp[0]) < html.indexOf('rel="stylesheet"'));
    assert.ok(html.indexOf('<meta charset="utf-8">') < html.indexOf(csp[0]));
});

test('index.html has no inline style attributes or inline event handlers', () => {
    assert.doesNotMatch(html, /\sstyle\s*=/);
    assert.doesNotMatch(html, /\son[a-z]+\s*=/i);
    assert.doesNotMatch(html, /javascript:/i);
});

test('scripts are external ES modules only', () => {
    const scriptTags = html.match(/<script\b[^>]*>/g) ?? [];
    assert.equal(scriptTags.length, 1);
    assert.match(scriptTags[0], /\bsrc="js\/app\.js"/);
    assert.match(scriptTags[0], /\btype="module"/);
});

test('Pico CSS is vendored and versioned locally', () => {
    const css = readFileSync(join(root, 'vendor', 'pico.min.css'), 'utf8');
    assert.match(css, /Pico CSS .* v2\.1\.1/);
    assert.ok(existsSync(join(root, 'vendor', 'PICO-LICENSE.txt')));
    assert.ok(html.includes('href="vendor/pico.min.css"'));
    assert.doesNotMatch(html, /cdn\.jsdelivr\.net/);
});

test('favicon, .nojekyll and noscript fallback are present', () => {
    assert.ok(existsSync(join(root, 'favicon.svg')));
    assert.ok(existsSync(join(root, '.nojekyll')));
    assert.match(html, /rel="icon" href="favicon\.svg"/);
    assert.match(html, /<noscript>/);
});

test('JavaScript sources avoid innerHTML, document.write, inline handlers and style mutations', () => {
    for (const [name, source] of Object.entries(jsSources)) {
        assert.ok(!source.includes('innerHTML'), `${name} must not use innerHTML`);
        assert.ok(!source.includes('document.write'), `${name} must not use document.write`);
        assert.ok(!source.includes('outerHTML'), `${name} must not use outerHTML`);
        assert.doesNotMatch(source, /\.style\./, `${name} must not mutate styles`);
        assert.doesNotMatch(
            source,
            /\son[a-z]+\s*=\s*["'`]/i,
            `${name} must not set inline handlers`
        );
        assert.doesNotMatch(source, /window\.[A-Za-z_$][\w$]*\s*=/, `${name} must not assign globals`);
    }
});

test('JavaScript modules import each other explicitly', () => {
    assert.match(jsSources['app.js'], /from '\.\/ui\.js'/);
    assert.match(jsSources['app.js'], /from '\.\/hublist-api\.js'/);
    assert.match(jsSources['hublist-api.js'], /from '\.\/hub-model\.js'/);
});
