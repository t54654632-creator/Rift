// Only loaded by the hidden --smoke window. Exercise the actual cover IPC.
addEventListener('load', async () => {
    if (!document.querySelector('audio') || typeof window.riftHandleNativeCommand !== 'function') return;
    if (!(await fetch('/api/library')).ok) return;
    if (!nowPlayingCover('https://avatars.yandex.net/test').startsWith('/api/img_proxy?url=')) return;
    const img = document.getElementById('np-cover');
    img.src = '/favicon.ico';
    await img.decode();
    state.queue = [{id:'sample'}];
    state.currentIndex = 0;
    img.dataset.tid = 'sample';
    islandVisible = true;
    sendIslandCover();
    islandVisible = false;
    window.ipc.postMessage('ready');
});
