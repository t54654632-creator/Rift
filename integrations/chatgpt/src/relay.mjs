import { randomUUID } from 'node:crypto';

export class Relay {
  constructor({ onlineMs = 35000, commandMs = 14000, pollMs = 20000 } = {}) {
    this.devices = new Map();
    this.onlineMs = onlineMs;
    this.commandMs = commandMs;
    this.pollMs = pollMs;
  }

  cleanup() {
    for (const [user, device] of this.devices) {
      if (Date.now() - device.lastSeen > this.onlineMs && !device.pending && !device.poll) this.devices.delete(user);
    }
  }

  async poll(user, deviceId) {
    this.cleanup();
    let device = this.devices.get(user);
    if (device && device.id !== deviceId) throw new Error('Another Rift device is connected to this account');
    if (!device) {
      device = { id: deviceId, lastSeen: Date.now(), pending: null, poll: null };
      this.devices.set(user, device);
    }
    if (device.poll) throw new Error('Device connection already polling');
    device.lastSeen = Date.now();
    if (device.pending && !device.pending.delivered) return this.deliver(device);
    return new Promise(resolve => {
      const finish = (command = null) => {
        clearTimeout(timer);
        device.poll = null;
        device.lastSeen = Date.now();
        resolve(command);
      };
      const timer = setTimeout(finish, this.pollMs);
      device.poll = finish;
    });
  }

  deliver(device) {
    const pending = device.pending;
    pending.delivered = true;
    const command = pending.command;
    if (device.poll) device.poll(command);
    return command;
  }

  execute(user, action, input) {
    const device = this.devices.get(user);
    if (!device || Date.now() - device.lastSeen > this.onlineMs) throw new Error('Your Rift device is offline. Start the companion on that device and sign into the same Rift account.');
    if (device.pending) throw new Error('Rift is already handling another request; try again in a moment.');
    return new Promise((resolve, reject) => {
      const command = { id: randomUUID(), action, input, expires: Date.now() + this.commandMs };
      const timer = setTimeout(() => {
        const delivered = device.pending?.delivered;
        device.pending = null;
        reject(new Error(delivered ? 'Rift did not confirm the result. Check the player before retrying.' : 'The device did not receive the request.'));
      }, this.commandMs);
      device.pending = { command, timer, resolve, delivered: false };
      if (device.poll) this.deliver(device);
    });
  }

  result(user, deviceId, commandId, result) {
    const device = this.devices.get(user);
    const pending = device?.pending;
    if (!device || device.id !== deviceId || !pending || !pending.delivered || pending.command.id !== commandId) return false;
    clearTimeout(pending.timer);
    device.pending = null;
    device.lastSeen = Date.now();
    pending.resolve(result);
    return true;
  }
}
