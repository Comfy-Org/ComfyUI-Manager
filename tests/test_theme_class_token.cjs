// Run with: node --test tests/test_theme_class_token.cjs
// Regression test for #3671: a theme name with spaces (e.g. "Dark (Better)")
// was used raw as a CSS class token in renderGrid, and DOMTokenList.add
// throws InvalidCharacterError on tokens with spaces, leaving every
// manager list empty. Lifts the real theme block out of each shipped
// renderGrid and runs it against a spec-faithful DOMTokenList stub.
const { readFileSync } = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const assert = require('node:assert/strict');

// Minimal DOMTokenList following the WHATWG DOM spec: add() throws
// InvalidCharacterError when the token is empty or contains ASCII whitespace.
class TokenList {
    constructor() { this._tokens = new Set(); }
    add(token) {
        if (token === '' || /[\t\n\f\r ]/.test(token)) {
            const err = new Error(`Failed to execute 'add' on 'DOMTokenList': The token provided ('${token}') contains HTML space characters, which are not valid in tokens.`);
            err.name = 'InvalidCharacterError';
            throw err;
        }
        this._tokens.add(token);
    }
    remove(token) { this._tokens.delete(token); }
    contains(token) { return this._tokens.has(token); }
    [Symbol.iterator]() { return this._tokens[Symbol.iterator](); }
}

function liftThemeBlock(file, prefix) {
    const source = readFileSync(path.join(__dirname, '..', 'js', file), 'utf8');
    const gridAt = source.indexOf('\trenderGrid() {');
    assert.ok(gridAt >= 0, `${file}: renderGrid must exist`);
    const start = source.indexOf('// update theme', gridAt);
    const end = source.indexOf('\n\t\tconst options = {', start);
    assert.ok(start >= 0 && end > start, `${file}: theme block boundaries must exist`);
    const block = source.slice(start, end);
    assert.ok(block.includes(`classList.add(\`${prefix}-`), `${file}: theme class add must exist`);
    return block;
}

function runThemeBlock(block, palette) {
    const classList = new TokenList();
    const manager = {
        element: { classList },
        app: { ui: { settings: { settingsValues: { 'Comfy.ColorPalette': palette } } } },
    };
    const fn = vm.runInNewContext(`(function() { ${block} })`, {
        window: { getComputedStyle: () => ({ getPropertyValue: () => '' }) },
        document: { body: {} },
        console,
    });
    fn.call(manager);
    return { manager, classList };
}

const cases = [
    ['custom-nodes-manager.js', 'cn-manager'],
    ['model-manager.js', 'cmm-manager'],
    ['node-usage-analyzer.js', 'nu-manager'],
];

for (const [file, prefix] of cases) {
    const block = liftThemeBlock(file, prefix);

    test(`${file}: built-in palettes keep their exact theme class`, () => {
        for (const palette of ['dark', 'light']) {
            const { classList } = runThemeBlock(block, palette);
            assert.ok(classList.contains(`${prefix}-${palette}`), `expected ${prefix}-${palette}`);
        }
    });

    test(`${file}: theme name with spaces ("Dark (Better)") does not throw`, () => {
        const { classList } = runThemeBlock(block, 'Dark (Better)');
        const added = [...classList].filter((c) => c.startsWith(`${prefix}-`));
        assert.equal(added.length, 1, 'exactly one theme class should be added');
        assert.ok(!/[\t\n\f\r ]/.test(added[0]), `theme class must not contain spaces: ${added[0]}`);
    });
}
