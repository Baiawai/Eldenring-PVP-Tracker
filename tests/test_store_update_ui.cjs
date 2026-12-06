// Exercise the real update page script with simulated Store responses.
'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');

function page() {
    class Element {
        constructor(dataset = {}) {
            this.dataset = dataset;
            this.hidden = false;
            this.disabled = false;
            this.textContent = '';
            this.listeners = {};
            this.attributes = {};
        }
        addEventListener(type, handler) { this.listeners[type] = handler; }
        setAttribute(name, value) { this.attributes[name] = String(value); }
        removeAttribute(name) { delete this.attributes[name]; }
        set value(value) { this.attributes.value = String(value); }
        get value() { return this.attributes.value; }
    }
    const els = {
        '.update-store': new Element(),
        '.update-direct': new Element(),
        '.update-close': new Element(),
        '.update-actions': new Element({
            preparing: 'preparing', checking: 'checking', waiting: 'waiting for Windows',
            downloading: 'downloading', downloadWait: 'starting download',
            installing: 'installing', completed: 'completed', error: 'error',
            canceled: 'canceled', unavailable: 'unavailable',
            disconnected: 'disconnected', retry: 'retry'
        }),
        '.update-progress': new Element(),
        '.update-progress-label': new Element(),
        '.update-progress-bar': new Element(),
        '.update-progress-value': new Element()
    };
    const responses = [];
    let timerId = 0;
    const timers = new Map();
    let redirected = null;
    const window = {
        setTimeout(fn) { const id = ++timerId; timers.set(id, fn); return id; },
        clearTimeout(id) { timers.delete(id); },
        location: {replace(url) { redirected = url; }}
    };
    async function fetch() {
        const status = responses.shift();
        assert.notEqual(status, undefined, 'unexpected request');
        if (status instanceof Error) throw status;
        return {ok: true, status: 200, json: async () => status};
    }
    const document = {querySelector: selector => els[selector], getElementById: () => null};
    const source = fs.readFileSync(path.join(__dirname, '../static/store-update.js'), 'utf8');
    const context = {window, document, fetch, AbortSignal, AbortController, Date, Number};
    responses.push({state: 'idle', progress: null});
    vm.runInNewContext(source, context);
    return {
        els, responses,
        async settle() { await new Promise(resolve => setImmediate(resolve)); },
        async poll(status) {
            responses.push(status);
            assert.equal(timers.size, 1, 'one scheduled status poll');
            const [id, fn] = timers.entries().next().value;
            timers.delete(id);
            fn();
            await this.settle();
        },
        get redirected() { return redirected; }
    };
}

test('preparation and Store checking are distinct active stages', async () => {
    const p = page();
    await p.settle();
    p.responses.push({state: 'preparing', progress: null});
    const request = p.els['.update-direct'].listeners.click();
    assert.equal(p.els['.update-progress-label'].textContent, 'preparing');
    assert.equal(p.els['.update-progress-bar'].value, undefined);
    assert.equal(p.els['.update-direct'].disabled, true);
    await request;
    await p.poll({state: 'checking', progress: null});
    assert.equal(p.els['.update-progress-label'].textContent, 'checking');
    assert.equal(p.els['.update-store'].attributes['aria-disabled'], 'true');
});

test('preparation uses the existing checking label on a cached template', async () => {
    const p = page();
    await p.settle();
    delete p.els['.update-actions'].dataset.preparing;
    p.responses.push({state: 'preparing', progress: null});
    await p.els['.update-direct'].listeners.click();
    assert.equal(p.els['.update-progress-label'].textContent, 'checking');
    assert.equal(p.els['.update-direct'].disabled, true);
    assert.equal(p.els['.update-progress-bar'].value, undefined);
    await p.poll({state: 'waiting', progress: null});
    assert.equal(p.els['.update-progress-label'].textContent, 'waiting for Windows');
});

test('waiting and zero download progress remain indeterminate until Store reports progress', async () => {
    const p = page();
    await p.settle();
    p.responses.push({state: 'waiting', progress: null});
    await p.els['.update-direct'].listeners.click();
    const label = p.els['.update-progress-label'];
    const bar = p.els['.update-progress-bar'];
    const value = p.els['.update-progress-value'];
    assert.equal(label.textContent, 'waiting for Windows');
    assert.equal(bar.value, undefined);
    assert.equal(p.els['.update-direct'].disabled, true);
    assert.equal(p.els['.update-store'].attributes['aria-disabled'], 'true');
    await p.poll({state: 'downloading', progress: 0});
    assert.equal(label.textContent, 'starting download');
    assert.equal(bar.value, undefined);
    assert.equal(value.textContent, '');
    await p.poll({state: 'downloading', progress: 32});
    assert.equal(label.textContent, 'downloading');
    assert.equal(bar.value, '32');
    assert.equal(value.textContent, '32%');
    await p.poll({state: 'installing', progress: null});
    assert.equal(label.textContent, 'installing');
    assert.equal(bar.value, undefined);
    await p.poll({state: 'completed', progress: 100});
    assert.equal(label.textContent, 'completed');
    assert.equal(value.textContent, '100%');
    assert.equal(p.els['.update-close'].hidden, false);
});

test('errors can be retried and a lost connection does not claim success', async () => {
    const p = page();
    await p.settle();
    p.responses.push({state: 'checking', progress: null});
    await p.els['.update-direct'].listeners.click();
    await p.poll({state: 'error', progress: null});
    assert.equal(p.els['.update-direct'].disabled, false);
    assert.equal(p.els['.update-direct'].textContent, 'retry');
    p.responses.push({state: 'waiting', progress: null});
    await p.els['.update-direct'].listeners.click();
    await p.poll(new Error('connection lost'));
    assert.equal(p.els['.update-progress-label'].textContent, 'disconnected');
    assert.equal(p.els['.update-progress-bar'].hidden, true);
    assert.equal(p.els['.update-direct'].disabled, true);
    await p.poll({state: 'idle', progress: null});
    assert.equal(p.redirected, '/');
});
