import { randomUUID } from 'node:crypto';
import { setTimeout as sleep } from 'node:timers/promises';
import { RiftClient } from './rift.mjs';

const domain = process.env.AUTH0_DOMAIN;
const clientId = process.env.AUTH0_DEVICE_CLIENT_ID;
const server = process.env.PUBLIC_URL;
if (!domain || !clientId || !server) throw new Error('Configure AUTH0_DOMAIN, AUTH0_DEVICE_CLIENT_ID and PUBLIC_URL before launching the companion.');
const base = new URL(server);
if (base.protocol !== 'https:' || base.pathname !== '/' || base.username || base.password || base.search || base.hash) throw new Error('PUBLIC_URL must be an HTTPS origin');
const issuer = new URL(`https://${domain}/`);
const audience = `${base.origin}/mcp`;
const rift = new RiftClient();
const deviceId = randomUUID();

async function oauth(path, fields) {
  const response = await fetch(new URL(path, issuer), {
    method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams(fields), signal: AbortSignal.timeout(15000), redirect: 'error',
  });
  return response.json();
}

async function login() {
  const authorization = await oauth('/oauth/device/code', { client_id: clientId, audience, scope: 'rift:device offline_access' });
  if (!authorization.device_code || !authorization.verification_uri || !authorization.user_code) throw new Error('Device login is unavailable; check the OAuth configuration.');
  console.log('Open the Rift sign-in page:', authorization.verification_uri);
  console.log('Enter this code on the sign-in page:', authorization.user_code);
  let interval = Math.max(5, Number(authorization.interval || 5));
  const end = Date.now() + Number(authorization.expires_in || 600) * 1000;
  while (Date.now() < end) {
    await sleep(interval * 1000);
    const token = await oauth('/oauth/token', { grant_type: 'urn:ietf:params:oauth:grant-type:device_code', client_id: clientId, device_code: authorization.device_code });
    if (token.access_token) return token;
    if (token.error === 'slow_down') interval += 5;
    else if (token.error !== 'authorization_pending') break;
  }
  throw new Error('Rift sign-in was not completed. Restart the companion to try again.');
}

async function call(path, token, body) {
  const response = await fetch(new URL(path, base), {
    method: 'POST', headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' },
    body: JSON.stringify(body), signal: AbortSignal.timeout(26000), redirect: 'error',
  });
  return { status: response.status, data: await response.json() };
}

let token = await login();
console.log('Connected to Rift account. Keep this companion open while using ChatGPT. Close it to disconnect.');
while (true) {
  try {
    const poll = await call('/device/poll', token.access_token, { device_id: deviceId });
    if (poll.status === 401) {
      const refreshed = token.refresh_token && await oauth('/oauth/token', { grant_type: 'refresh_token', client_id: clientId, refresh_token: token.refresh_token });
      token = refreshed?.access_token ? { ...refreshed, refresh_token: refreshed.refresh_token || token.refresh_token } : await login();
      continue;
    }
    if (poll.status !== 200) { await sleep(5000); continue; }
    const command = poll.data.command;
    if (!command || Date.now() >= command.expires - 1000) continue;
    let result;
    try { result = await rift.execute(command.action, command.input); }
    catch (error) { result = { error: error.message || 'Rift action failed' }; }
    // A command is executed once; an uncertain result never triggers an automatic retry.
    await call('/device/result', token.access_token, { device_id: deviceId, command_id: command.id, result });
  } catch (error) {
    console.warn('Rift companion connection interrupted; reconnecting.', error.name);
    await sleep(3000);
  }
}
