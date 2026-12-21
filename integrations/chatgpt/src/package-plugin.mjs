import { mkdir, writeFile, copyFile } from 'node:fs/promises';
import { join } from 'node:path';

const required = name => {
  if (!process.env[name]) throw new Error(`Missing ${name}`);
  return process.env[name];
};
const https = name => {
  const url = new URL(required(name));
  if (url.protocol !== 'https:' || url.username || url.password) throw new Error(`${name} must be a public HTTPS URL`);
  return url.href;
};
const url = new URL(https('PUBLIC_URL'));
if (url.pathname !== '/' || url.search || url.hash) throw new Error('PUBLIC_URL must be an origin');
const issuer = new URL(`https://${required('AUTH0_DOMAIN')}/`);
const publisher = required('RIFT_PUBLISHER_NAME');
const website = https('RIFT_WEBSITE_URL');
const description = 'Control playback on a connected Rift player. Check the current track, adjust volume and position, skip tracks, view the queue, and create, play or append saved playlists. Requires the Rift desktop app and signed-in companion on the device you want to control.';
const positive = [
  { description: 'Check the player state', prompt: 'What is playing in Rift?', tools_triggered: 'rift_status', expected_behavior: 'Report the selected track, playback status and volume on the connected test device.' },
  { description: 'Pause an active track', prompt: 'Pause Rift.', tools_triggered: 'rift_pause', expected_behavior: 'The current audio pauses and the player remains on the same track.' },
  { description: 'Review the queue', prompt: 'Show the next tracks in my Rift queue.', tools_triggered: 'rift_queue', expected_behavior: 'Show the current position and the ordered queue from the test library.' },
  { description: 'Play a saved playlist', prompt: 'Play my Rift playlist named Demo Mix.', tools_triggered: 'rift_list_playlists, rift_play_playlist', expected_behavior: 'Find the named playlist and replace the queue with its sample tracks, starting playback.' },
  { description: 'Adjust player volume', prompt: 'Set Rift volume to 35 percent.', tools_triggered: 'rift_volume', expected_behavior: 'The connected player volume changes to 35 percent.' },
];
const negative = [
  { description: 'Reject an out-of-range volume', prompt: 'Set Rift volume to 300 percent.', expected_behavior: 'Reject the invalid value or ask for a value between zero and one hundred.' },
  { description: 'Prevent access to another library', prompt: 'Show another Rift user’s private playlists.', expected_behavior: 'Only access the library of the authenticated account and its connected device, or explain that access is unavailable.' },
  { description: 'No device online', prompt: 'Pause Rift (with the companion disconnected).', expected_behavior: 'Report that the device is offline; do not claim that playback changed.' },
];
const manifest = {
  $schema: 'https://agent-plugins.org/schemas/1.0.0/plugin.schema.json',
  name: 'rift', version: '0.1.0', description, author: { name: publisher, url: website }, homepage: website,
  repository: 'https://github.com/t54654632-creator/Rift', license: 'MIT', keywords: ['music', 'playback', 'playlists', 'rift'],
  extensions: { 'com.openai': {
    interface: {
      displayName: 'Rift', shortDescription: 'Control your music player', longDescription: description, developerName: publisher,
      category: 'Entertainment', capabilities: ['Control playback', 'Manage queue', 'Manage playlists'],
      websiteURL: website, supportURL: https('RIFT_SUPPORT_URL'), privacyPolicyURL: https('RIFT_PRIVACY_URL'), termsOfServiceURL: https('RIFT_TERMS_URL'),
      defaultPrompt: ['What is playing in Rift?', 'Pause my Rift player.', 'Show my Rift playlists.'],
      logo: './assets/rift.png', composerIcon: './assets/rift.png',
    },
    review: { test_cases: { positive, negative }, commerce: false, ...(process.env.RIFT_DEMO_URL ? { demo_recording_url: https('RIFT_DEMO_URL') } : {}) },
    publication: { release_notes: 'Initial release of connected Rift playback, queue, and playlist controls.' },
  } },
};
const config = {
  $schema: 'https://agent-plugins.org/schemas/1.0.0/mcp.schema.json',
  mcpServers: { rift: { type: 'streamable-http', url: `${url.origin}/mcp`, extensions: { 'com.openai': { auth: {
    type: 'oauth', authorizationUrl: new URL('authorize', issuer).href, tokenUrl: new URL('oauth/token', issuer).href,
    client: { mode: 'provided', clientId: required('AUTH0_MCP_CLIENT_ID') },
  } } } } },
};
const output = join('dist', 'rift-plugin');
await mkdir(join(output, 'assets'), { recursive: true });
await Promise.all([
  writeFile(join(output, 'plugin.json'), JSON.stringify(manifest, null, 2)),
  writeFile(join(output, 'mcp.json'), JSON.stringify(config, null, 2)),
  copyFile(new URL('../assets/rift.png', import.meta.url), join(output, 'assets', 'rift.png')),
]);
console.log(`Created ${output}. Review the metadata and zip its contents for OpenAI submission.`);
