import { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js';
import { z } from 'zod';

const empty = {};
const page = { offset: z.number().int().min(0).optional(), limit: z.number().int().min(1).max(50).optional() };
const playlist = { playlist_id: z.number().int().positive() };

// action, title, description, input fields, read-only, idempotent
export const definitions = {
  status: ['Current playback', 'Read the currently playing track, progress, volume, and playback state in Rift.', empty, true, true],
  queue: ['Playback queue', 'Read an ordered page of tracks in the Rift playback queue, including the current position.', page, true, true],
  list_playlists: ['List playlists', 'Read a page of playlists already saved in the connected Rift library.', page, true, true],
  get_playlist: ['Read playlist', 'Read a page of tracks in a saved Rift playlist by its playlist ID.', { ...playlist, ...page }, true, true],
  play: ['Resume playback', 'Resume the current track or start the existing playback queue in Rift.', empty, false, true],
  pause: ['Pause playback', 'Pause the current audio in Rift.', empty, false, true],
  next: ['Next track', 'Ask Rift to advance to the next track in its playback queue.', empty, false, false],
  prev: ['Previous track', 'Ask Rift to go back using its previous-track behavior.', empty, false, false],
  volume: ['Set volume', 'Set the Rift player volume to a specified percentage.', { percent: z.number().int().min(0).max(100) }, false, true],
  seek: ['Seek in track', 'Set the position in the current track, in seconds.', { seconds: z.number().finite().min(0) }, false, true],
  play_queue_item: ['Play queued track', 'Play the track at a zero-based queue index. Use its ID from a recent queue read to detect queue changes.', { index: z.number().int().min(0), track_id: z.string().min(1).max(250) }, false, false],
  play_playlist: ['Play playlist', 'Start playback from a saved playlist; this replaces the current playback queue.', playlist, false, false],
  queue_playlist: ['Append playlist', 'Append tracks from a saved playlist to the existing playback queue without starting playback.', playlist, false, false],
  create_playlist: ['Create playlist', 'Create an empty playlist in the connected Rift library.', { name: z.string().trim().min(1).max(80), description: z.string().max(240).optional() }, false, false],
  add_current_to_playlist: ['Save current track', 'Add the currently selected track to a saved Rift playlist, using its playlist ID.', playlist, false, false],
};

export function parseAction(action, input) {
  if (!Object.hasOwn(definitions, action)) throw new Error('Unsupported Rift action');
  return z.object(definitions[action][2]).strict().parse(input);
}

export function createMcp(execute) {
  const server = new McpServer({ name: 'Rift', version: '0.1.0' });
  for (const [action, [title, description, inputSchema, readOnlyHint, idempotentHint]] of Object.entries(definitions)) {
    server.registerTool(`rift_${action}`, {
      title, description, inputSchema,
      annotations: { readOnlyHint, destructiveHint: action === 'play_playlist', idempotentHint, openWorldHint: false },
    }, async (input) => {
      try {
        const result = await execute(action, parseAction(action, input ?? {}));
        if (result?.error) return { isError: true, content: [{ type: 'text', text: String(result.error) }] };
        return { content: [{ type: 'text', text: JSON.stringify(result) }] };
      } catch (error) {
        return { isError: true, content: [{ type: 'text', text: error.message || 'Rift is unavailable.' }] };
      }
    });
  }
  return server;
}
