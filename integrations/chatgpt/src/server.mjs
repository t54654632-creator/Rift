import express from 'express';
import { createRemoteJWKSet, jwtVerify } from 'jose';
import { StreamableHTTPServerTransport } from '@modelcontextprotocol/sdk/server/streamableHttp.js';
import { createMcp } from './tools.mjs';
import { Relay } from './relay.mjs';

function required(name) {
  const value = process.env[name];
  if (!value) throw new Error(`Missing ${name}`);
  return value;
}

const publicUrl = new URL(process.env.PUBLIC_URL || process.env.RENDER_EXTERNAL_URL || required('PUBLIC_URL'));
const issuer = new URL(`https://${required('AUTH0_DOMAIN')}/`);
if (publicUrl.protocol !== 'https:' || publicUrl.pathname !== '/' || publicUrl.search || publicUrl.hash || publicUrl.username || publicUrl.password) throw new Error('PUBLIC_URL must be an HTTPS origin');
const resource = `${publicUrl.origin}/mcp`;
const controlClient = required('AUTH0_MCP_CLIENT_ID');
const deviceClient = required('AUTH0_DEVICE_CLIENT_ID');
if (controlClient === deviceClient) throw new Error('Use separate OAuth clients for ChatGPT and Rift devices');
const jwks = createRemoteJWKSet(new URL('.well-known/jwks.json', issuer));
const relay = new Relay();
setInterval(() => relay.cleanup(), 60000).unref();

const app = express();
app.disable('x-powered-by');
app.use(express.json({ limit: '128kb' }));
app.use((_req, res, next) => { res.set('Cache-Control', 'no-store'); next(); });

const metadata = { resource, authorization_servers: [issuer.href], scopes_supported: ['rift:control'], bearer_methods_supported: ['header'], resource_name: 'Rift' };
app.get(['/.well-known/oauth-protected-resource', '/.well-known/oauth-protected-resource/mcp'], (_req, res) => res.json(metadata));
app.get('/health', (_req, res) => res.json({ ok: true, service: 'Rift' }));
app.get('/.well-known/openai-apps-challenge', (_req, res) => {
  const challenge = process.env.OPENAI_DOMAIN_CHALLENGE;
  if (!challenge) return res.sendStatus(404);
  res.type('text/plain').send(challenge);
});

function authorize(clientId, scope) {
  return async (req, res, next) => {
    const reject = () => {
      res.set('WWW-Authenticate', `Bearer resource_metadata="${publicUrl.origin}/.well-known/oauth-protected-resource/mcp", scope="${scope}"`);
      return res.status(401).json({ error: 'Authorization required' });
    };
    const token = req.headers.authorization?.match(/^Bearer ([^\s]+)$/i)?.[1];
    if (!token) return reject();
    try {
      const { payload } = await jwtVerify(token, jwks, { issuer: issuer.href, audience: resource, algorithms: ['RS256'], requiredClaims: ['sub', 'exp'] });
      if (payload.azp !== clientId || !String(payload.scope || '').split(' ').includes(scope) || typeof payload.sub !== 'string') return reject();
      req.user = payload.sub;
      next();
    } catch { return reject(); }
  };
}

app.all('/mcp', authorize(controlClient, 'rift:control'), async (req, res) => {
  if (req.method !== 'POST') return res.status(405).json({ jsonrpc: '2.0', error: { code: -32000, message: 'Method not allowed' }, id: null });
  const origin = req.headers.origin;
  if (origin && origin !== 'https://chatgpt.com' && origin !== publicUrl.origin) return res.sendStatus(403);
  const server = createMcp((action, input) => relay.execute(req.user, action, input));
  const transport = new StreamableHTTPServerTransport({ sessionIdGenerator: undefined, enableJsonResponse: true });
  res.once('close', () => { void server.close(); });
  await server.connect(transport);
  await transport.handleRequest(req, res, req.body);
});

const deviceAuth = authorize(deviceClient, 'rift:device');
const isId = value => typeof value === 'string' && /^[a-f0-9-]{36}$/i.test(value);
app.post('/device/poll', deviceAuth, async (req, res) => {
  const deviceId = req.body?.device_id;
  if (!isId(deviceId)) return res.status(400).json({ error: 'Invalid device ID' });
  try { res.json({ command: await relay.poll(req.user, deviceId) }); }
  catch (error) { res.status(409).json({ error: error.message }); }
});
app.post('/device/result', deviceAuth, (req, res) => {
  const { device_id, command_id, result } = req.body || {};
  if (!isId(device_id) || !isId(command_id) || !result || typeof result !== 'object' || Array.isArray(result)) return res.status(400).json({ error: 'Invalid device result' });
  if (!relay.result(req.user, device_id, command_id, result)) return res.status(404).json({ error: 'Request expired or unknown' });
  res.json({ ok: true });
});

app.use((error, _req, res, _next) => {
  console.error('Request rejected:', error.name);
  if (!res.headersSent) res.status(error.status === 413 ? 413 : 400).json({ error: 'Request failed' });
});
app.listen(Number(process.env.PORT || 3000), '0.0.0.0', () => console.log('Rift MCP broker is ready'));
