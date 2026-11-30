'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const source = fs.readFileSync(path.join(__dirname, '..', 'static', 'steam-game-launch.js'), 'utf8');
const tick = () => new Promise(resolve => setImmediate(resolve));
function reply(status, data) {
  return {ok:status >= 200 && status < 300, status, json:async () => data};
}
function setup(queue, cachedTemplate = false) {
  function classList(initial = []) {
    const values = new Set(initial);
    return {add:v => values.add(v), remove:v => values.delete(v), contains:v => values.has(v),
      toggle:(v, force) => { if (force) values.add(v); else values.delete(v); }};
  }
  const row = {hidden:true, classList:classList(['hide'])};
  const listeners = {};
  const group = {classList:classList(['yes-no-control'])};
  const input = {checked:false, disabled:true, hidden:true, nextElementSibling:group, addEventListener:(name, handler) => {listeners[name] = handler;}, dispatchEvent:() => true};
  const status = {};
  const retryListeners = {};
  const retry = {hidden:true, disabled:false, classList:classList(['hide']), addEventListener:(name, handler) => {retryListeners[name] = handler;}};
  const hint = {hidden:true, classList:classList(['hide'])};
  const nodes = {steam_game_launch_row:row, steam_game_launch:input, steam_game_launch_status:status,
    steam_game_launch_retry:retry, steam_game_launch_retry_hint:hint};
  if (cachedTemplate) {
    delete nodes.steam_game_launch_retry;
    delete nodes.steam_game_launch_retry_hint;
    input.parentElement = {appendChild:node => { nodes[node.id] = node; }};
  }
  const calls = [];
  const context = {
    document:{getElementById:id => nodes[id], createElement:tag => ({tag, dataset:{}, classList:classList(),
      addEventListener:(name, handler) => {retryListeners[name] = handler;}})},
    window:{uiSetStatus:(node, key) => {node.key = key || null;}, uiT:(_key, fallback) => fallback},
    fetch:async (url, options) => {
      calls.push({url, options});
      const item = queue.shift();
      if (item instanceof Error) throw item;
      if (!item) throw new Error('unexpected request');
      return item;
    },
    Event:class { constructor(type) { this.type = type; } }
  };
  vm.runInNewContext(source, context);
  return {row, input, status, calls, listeners, group, retry:nodes.steam_game_launch_retry,
    retryListeners, hint:nodes.steam_game_launch_retry_hint};
}

test('Only a confirmed backend state is displayed; enabling and disabling use its response', async () => {
  const state = setup([reply(200,{enabled:false}), reply(200,{enabled:true}), reply(200,{enabled:false})]);
  await tick();
  assert.equal(state.row.hidden,false);
  assert.equal(state.input.checked,false);
  assert.equal(state.input.disabled,false);
  state.input.checked = true;
  await state.listeners.change();
  assert.equal(JSON.parse(state.calls[1].options.body).enabled,true);
  assert.equal(state.input.checked,true);
  state.input.checked = false;
  await state.listeners.change();
  assert.equal(JSON.parse(state.calls[2].options.body).enabled,false);
  assert.equal(state.input.checked,false);
});

test('A rejected write rechecks the real setting and explains why', async () => {
  for (const [reason, key] of [['steam_open','steam_game_launch_steam_open'], ['incompatible','steam_game_launch_incompatible']]) {
    const state = setup([reply(200,{enabled:false}), reply(409,{reason}), reply(200,{enabled:false})]);
    await tick();
    state.input.checked = true;
    await state.listeners.change();
    assert.equal(state.input.checked,false);
    assert.equal(state.input.disabled,false);
    assert.equal(state.status.key,key);
    assert.equal(state.calls.length,3);
  }
});

test('A lost response is reconciled by reading back the effective state', async () => {
  const state = setup([reply(200,{enabled:false}), new Error('network'), reply(200,{enabled:true})]);
  await tick();
  state.input.checked = true;
  await state.listeners.change();
  assert.equal(state.input.checked,true);
  assert.equal(state.status.key,'steam_game_launch_error');
});

test('A missing or not-ready backend keeps the setting hidden', async () => {
  for (const reason of [{}, {reason:'not_ready'}]) {
    const state = setup([reply(404,reason)]);
    await tick();
    assert.equal(state.row.hidden,true);
    assert.equal(state.input.disabled,true);
    assert.equal(state.retry.hidden,true);
  }
});

test('An unavailable or malformed backend shows a neutral state and a retry button', async () => {
  for (const initial of [reply(503,{reason:'unavailable'}), reply(409,{reason:'steam_open'}), reply(200,{enabled:'false'}), new Error('offline')]) {
    const state = setup([initial]);
    await tick();
    assert.equal(state.row.hidden,false);
    assert.equal(state.input.disabled,true);
    assert.equal(state.group.classList.contains('hide'),true);
    assert.equal(state.retry.hidden,false);
    assert.equal(state.retry.disabled,false);
  }
  const state = setup([reply(200,{enabled:false}), new Error('network'), new Error('offline')]);
  await tick();
  state.input.checked = true;
  await state.listeners.change();
  assert.equal(state.row.hidden,false);
  assert.equal(state.input.disabled,true);
  assert.equal(state.group.classList.contains('hide'),true);
  assert.equal(state.retry.hidden,false);
});

test('Retry displays only the confirmed state after Steam is closed', async () => {
  const state = setup([reply(503,{reason:'unavailable'}), reply(200,{enabled:true})]);
  await tick();
  assert.equal(state.status.key,'online_steam_status_unavailable');
  assert.equal(state.hint.hidden,false);
  await state.retryListeners.click();
  assert.equal(state.input.checked,true);
  assert.equal(state.input.disabled,false);
  assert.equal(state.group.classList.contains('hide'),false);
  assert.equal(state.retry.hidden,true);
  assert.equal(state.hint.hidden,false);
  assert.equal(state.status.key,null);
});

test('Cached template with the old setting gains a translated retry control', async () => {
  const state = setup([reply(503,{reason:'unavailable'}), reply(200,{enabled:false})], true);
  await tick();
  assert.equal(state.retry.dataset.i18n, 'online_steam_retry');
  assert.equal(state.hint.dataset.i18n, 'game_launcher_help');
  assert.equal(state.retry.hidden, false);
  await state.retryListeners.click();
  assert.equal(state.input.disabled, false);
  assert.equal(state.input.checked, false);
});

test('A cached template without the new controls remains safe', () => {
  assert.doesNotThrow(() => vm.runInNewContext(source, {document:{getElementById:() => null}}));
});

test('Windows startup blocks remain visible and can still be disabled', async () => {
  const state = setup([reply(200,{enabled:true,reason:'disabled_by_user'}), reply(200,{enabled:false,reason:null})]);
  await tick();
  assert.equal(state.calls[0].url, '/game-launcher');
  assert.equal(state.status.key,'game_launcher_windows_blocked');
  assert.equal(state.input.checked,true);
  assert.equal(state.input.disabled,false);
  state.input.checked = false;
  await state.listeners.change();
  assert.equal(state.input.checked,false);
  assert.equal(state.status.key,null);
});

test('Retry can resume a stopped companion without switching the preference off', async () => {
  const state = setup([reply(200,{enabled:true,reason:'helper_stopped'}), reply(200,{enabled:true,reason:null})]);
  await tick();
  assert.equal(state.retry.hidden,false);
  await state.retryListeners.click();
  assert.equal(state.calls[1].options.method, 'POST');
  assert.equal(state.input.checked,true);
  assert.equal(state.retry.hidden,true);
});
