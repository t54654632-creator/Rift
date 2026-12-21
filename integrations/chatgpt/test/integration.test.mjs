import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFile } from 'node:fs/promises';
import vm from 'node:vm';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { InMemoryTransport } from '@modelcontextprotocol/sdk/inMemory.js';
import { createMcp, parseAction } from '../src/tools.mjs';
import { Relay } from '../src/relay.mjs';

test('MCP exposes the complete tool set and validates input', async () => {
  const calls = [];
  const server = createMcp(async (action, input) => { calls.push({ action, input }); return { ok: true }; });
  const [serverTransport, clientTransport] = InMemoryTransport.createLinkedPair();
  await server.connect(serverTransport);
  const client = new Client({ name: 'test', version: '1.0.0' });
  await client.connect(clientTransport);
  const { tools } = await client.listTools();
  assert.equal(tools.length, 15);
  assert.equal(tools.find(t => t.name === 'rift_status').annotations.readOnlyHint, true);
  assert.equal(tools.find(t => t.name === 'rift_play_playlist').annotations.destructiveHint, true);
  const good = await client.callTool({ name: 'rift_volume', arguments: { percent: 42 } });
  assert.notEqual(good.isError, true);
  assert.deepEqual(calls, [{ action: 'volume', input: { percent: 42 } }]);
  await client.close();
  await server.close();
  assert.throws(() => parseAction('volume', { percent: 200 }));
  assert.throws(() => parseAction('status', { url: 'https://other.invalid' }));
  assert.throws(() => parseAction('delete_playlist', { playlist_id: 1 }));
});

test('remote relay delivers once, refuses cross-account responses, and reports offline devices', async () => {
  const relay = new Relay({ pollMs: 100, commandMs: 200 });
  const poll = relay.poll('alice', 'device-a');
  assert.throws(() => relay.execute('bob', 'pause', {}), /offline/);
  const resultPromise = relay.execute('alice', 'pause', {});
  const command = await poll;
  assert.equal(command.action, 'pause');
  assert.throws(() => relay.execute('alice', 'next', {}), /already handling/);
  assert.equal(relay.result('bob', 'device-a', command.id, { ok: true }), false);
  assert.equal(relay.result('alice', 'device-b', command.id, { ok: true }), false);
  assert.equal(relay.result('alice', 'device-a', command.id, { ok: true }), true);
  assert.deepEqual(await resultPromise, { ok: true });
  assert.equal(relay.result('alice', 'device-a', command.id, { ok: true }), false);
  assert.equal(await relay.poll('alice', 'device-a'), null);
});

test('a timed-out delivered command is never replayed', async () => {
  const relay = new Relay({ pollMs: 20, commandMs: 30 });
  const poll = relay.poll('alice', 'device-a');
  const outcome = relay.execute('alice', 'next', {});
  const command = await poll;
  await assert.rejects(outcome, /did not confirm/);
  assert.equal(relay.result('alice', 'device-a', command.id, {}), false);
  assert.equal(await relay.poll('alice', 'device-a'), null);
});

test('real Rift player bridge reads queue, plays playlists, and rejects stale queue entries', async () => {
  const source = await readFile(new URL('../../../web/static/js/player.js', import.meta.url), 'utf8');
  const playerCode = source.slice(source.indexOf('function chatGPTTrack('), source.indexOf('async function toggleDesktopIsland('));
  const first = { id: 'one', title: 'First', artist: 'Example', duration: 123, url: 'private' };
  const second = { id: 'two', title: 'Second', artist: 'Example', duration: 234 };
  const state = { queue: [first], currentIndex: 0 };
  let posted;
  const context = {
    state, audio: { src: 'file', paused: false, muted: false, currentTime: 4, duration: 123, volume: 0.6 },
    getCurrentTrack: () => state.queue[state.currentIndex],
    playQueue: (tracks, index) => { state.queue = tracks; state.currentIndex = index; },
    playIndex: index => { state.currentIndex = index; },
    window: { riftHandleNativeCommand: () => {} },
    fetch: async (path, options) => {
      if (path === '/api/chatgpt/result') { posted = JSON.parse(options.body); return { ok: true }; }
      if (path === '/api/playlists/7') return { ok: true, json: async () => ({ id: 7, name: 'Test', tracks: [first, second] }) };
      throw new Error('Unexpected request');
    },
  };
  vm.createContext(context);
  vm.runInContext(playerCode, context);
  const run = async (action, value = {}) => {
    posted = null;
    await context.handleChatGPTRequest({ id: 'test', deadline: Date.now() / 1000 + 5, action, value });
    return posted.result;
  };
  const queue = await run('queue');
  assert.equal(queue.total, 1);
  assert.equal(queue.items[0].id, 'one');
  assert.equal(queue.items[0].url, undefined);
  const play = await run('play_playlist', { playlist_id: 7 });
  assert.equal(play.accepted, true);
  assert.equal(state.queue.length, 2);
  assert.match((await run('play_queue_item', { index: 1, track_id: 'wrong' })).error, /Queue changed/);
  assert.equal(state.currentIndex, 0);
  assert.equal((await run('play_queue_item', { index: 1, track_id: 'two' })).accepted, true);
  assert.equal(state.currentIndex, 1);
  assert.equal((await run('queue_playlist', { playlist_id: 7 })).queue_length, 4);
  assert.equal(state.currentIndex, 1);
  posted = null;
  await context.handleChatGPTRequest({ id: 'expired', deadline: 0, action: 'play_queue_item', value: { index: 0, track_id: 'one' } });
  assert.equal(posted, null);
  assert.equal(state.currentIndex, 1);
});
