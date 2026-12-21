import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js';
import { createMcp } from './tools.mjs';
import { RiftClient } from './rift.mjs';

const rift = new RiftClient();
await createMcp((action, input) => rift.execute(action, input)).connect(new StdioServerTransport());
