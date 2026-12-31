// Only loaded by the hidden --smoke window. Exercise the actual cover IPC.
addEventListener('load', async () => {
    if (!document.querySelector('audio') || typeof window.riftHandleNativeCommand !== 'function') return;
    if (!(await fetch('/api/library')).ok) return;
    if (!nowPlayingCover('https://avatars.yandex.net/test').startsWith('/api/img_proxy?url=')) return;
    if (!window.RiftSpotify || typeof crypto.subtle?.digest !== 'function') return;
    // Simulate catalog metadata in the hidden WebView. Never call a provider or write to the library.
    const realFetch=window.fetch;
    try {
        window.fetch=(url,opts)=>{
            if (String(url)==='/api/spotify/preview') return Promise.resolve(Response.json({
                name:'Fixture',items:[{name:'Example',artist:'Rift Fixture'}]
            }));
            if (String(url).startsWith('/api/search?')) return Promise.resolve(Response.json({
                tracks:[{id:'abcdefghijk',source:'ytm',artist:'Rift Fixture',title:'Example'}]
            }));
            return realFetch(url,opts);
        };
        openImportUrlModal();
        const example='https://open.spotify.com/playlist/'+'A'.repeat(22);
        document.getElementById('import-url-input').value=example;
        await submitImportPlaylistUrl();
        if (!document.getElementById('sp-modal').open || document.getElementById('sp-url').value!==example) return;
        for(let i=0;i<60 && document.getElementById('sp-preview').hidden;i++) await new Promise(r=>setTimeout(r,75));
        if(document.getElementById('sp-preview').hidden || !document.getElementById('sp-note').textContent.includes('1 из 1')) return;
        document.getElementById('sp-close').click();
        RiftSpotify.fromFile(new File([JSON.stringify({tracks:[{artist:'Rift Fixture',track:'Example'}]})],'YourLibrary.json'));
        for(let i=0;i<60 && document.getElementById('sp-preview').hidden;i++) await new Promise(r=>setTimeout(r,75));
        if(document.getElementById('sp-preview').hidden || !document.getElementById('sp-rows').textContent.includes('Example') ||
           document.getElementById('sp-commit').disabled) return;
        document.getElementById('sp-close').click();
    } finally {window.fetch=realFetch}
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
