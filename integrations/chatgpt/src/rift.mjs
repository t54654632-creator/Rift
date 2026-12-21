import { parseAction } from './tools.mjs';

export class RiftClient {
  constructor(port = process.env.RIFT_PORT) {
    const parsed = Number(port);
    if (port && (!Number.isInteger(parsed) || parsed < 1 || parsed > 65535)) throw new Error('Invalid RIFT_PORT');
    // Both the repository release and the newer desktop build reserve a range of ports.
    this.ports = port ? [parsed] : Array.from({ length: 20 }, (_, i) => [18426 + i, 8000 + i]).flat();
    this.port = null;
  }

  async findPort() {
    const candidates = this.port ? [this.port, ...this.ports.filter(port => port !== this.port)] : this.ports;
    for (let offset = 0; offset < candidates.length; offset += 10) {
      try {
        const found = await Promise.any(candidates.slice(offset, offset + 10).map(async port => {
          const response = await fetch(`http://127.0.0.1:${port}/api/health`, { signal: AbortSignal.timeout(450), redirect: 'error' });
          const health = await response.json();
          if (!response.ok || health.ok !== true || typeof health.version !== 'string' || typeof health.python_version !== 'string') throw new Error('Not Rift');
          return port;
        }));
        this.port = found;
        return found;
      } catch { /* Continue discovery only before a tool action is issued. */ }
    }
    throw new Error('Rift is not running on this device. Open Rift and try again.');
  }

  async execute(action, input) {
    const value = parseAction(action, input);
    const port = await this.findPort();
    let response;
    try {
      response = await fetch(`http://127.0.0.1:${port}/api/chatgpt/request`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action, value }), signal: AbortSignal.timeout(10000), redirect: 'error',
      });
    } catch {
      throw new Error('Rift lost the connection. For playback or playlist changes, check the player before trying again.');
    }
    if (response.status === 404) throw new Error('This Rift version does not support the ChatGPT companion. Update Rift.');
    const result = await response.json();
    if (!response.ok || result.error) throw new Error(result.error || 'Rift could not complete the request.');
    return result;
  }
}
