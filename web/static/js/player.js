const isAndroidApp = new URLSearchParams(window.location.search).get('android') === '1' || Boolean(window.RiftAndroid);
if (isAndroidApp) { document.body.classList.add('is-android'); }
const DEFAULT_COVER = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='120' height='120'%3E%3Crect width='120' height='120' fill='%23181822'/%3E%3Ccircle cx='60' cy='60' r='34' fill='none' stroke='%231ed760' stroke-width='3' opacity='0.5'/%3E%3Ctext x='50%25' y='54%25' dominant-baseline='middle' text-anchor='middle' fill='%239498ad' font-size='34'%3E%E2%99%AB%3C/text%3E%3C/svg%3E";
const WAVE_BARS = 64;

function getCustomCoverUrl(entityType, entityId) {
    if (!entityType || entityId == null || entityId === '') return '';
    const map = (typeof state !== 'undefined' && state.customCovers) ? state.customCovers : null;
    if (!map) return '';
    return String(map[`${entityType}:${entityId}`] || '').trim();
}

function coverImgSrc(url, trackId = '', entityType = '', entityId = '') {
    const tid = String(trackId || '').trim();
    let customU = '';
    if (entityType && entityId !== '' && entityId != null) {
        customU = getCustomCoverUrl(entityType, entityId);
    } else if (tid) {
        customU = getCustomCoverUrl('track', tid);
    }
    let u = String(customU || url || '').trim();
    if (u.startsWith('//')) u = 'https:' + u;
    if (!u) {
        if (/^[A-Za-z0-9_-]{11}$/.test(tid)) {
            return `/api/img_proxy?tid=${encodeURIComponent(tid)}`;
        }
        return DEFAULT_COVER;
    }
    if (u.startsWith('data:') || u.startsWith('/api/img_proxy') || u.startsWith('/api/offline/cover/') || u.startsWith('/api/custom_media/')) return u;
    if (/^https?:\/\/[^/]*sndcdn\.com\//i.test(u)) {
        u = u.replace(/-(?:large|t200x200|t300x300)\./i, '-t500x500.');
    } else if (/^https?:\/\/avatars\.yandex\.net\//i.test(u)) {
        u = u.replace(/\/(?:50x50|100x100|200x200|%%)(?=$|\?)/i, '/400x400');
    }
    if (/^https?:\/\/([^/]*\.)?(googleusercontent\.com|ggpht\.com|ytimg\.com|gstatic\.com|youtube\.com)(\/|$)/i.test(u)) {
        return `/api/img_proxy?url=${encodeURIComponent(u)}${tid ? '&tid=' + encodeURIComponent(tid) : ''}`;
    }
    return u;
}

window.riftImgErr = function (img) {
    if (!img || img.dataset.riftFb === '2') return;
    const raw = img.dataset.rawSrc || img.getAttribute('src') || '';
    const tid = img.dataset.tid || '';
    if (img.dataset.riftFb !== '1' && raw && !raw.startsWith('data:') && !raw.includes('/api/img_proxy')) {
        img.dataset.riftFb = '1';
        const norm = raw.startsWith('//') ? 'https:' + raw : raw;
        img.src = `/api/img_proxy?url=${encodeURIComponent(norm)}${tid ? '&tid=' + encodeURIComponent(tid) : ''}`;
        return;
    }
    img.dataset.riftFb = '2';
    img.src = DEFAULT_COVER;
};


const state = {
    view: 'home',
    audioQuality: (function() { try { const q = localStorage.getItem('rift_audio_quality_v1') || 'auto'; return ['auto','128','192','320'].includes(q) ? q : 'auto'; } catch (e) { return 'auto'; } })(),
    netDiagLog: [],
    ymEnabled: false,
    ymAccount: '',
    dzEnabled: false,
    dzFlac: false,
    vkEnabled: false,
    ymLikesTracks: [],
    ymLikesPage: 0,
    ymLikesHasMore: false,
    ymPlTracks: [],
    ymPlPage: 0,
    ymPlHasMore: false,
    ymPlKind: null,
    ymPlTitle: '',
    searchQuery: '',
    searchTab: 'all',
    searchData: { tracks: [], ym_tracks: [], sc_tracks: [], free_tracks: [], artists: [], albums: [] },
    radioTag: 'top',
    radioStations: [],
    tasteMix: null,
    tasteMixTracks: [],
    tasteMixDirty: false,
    lrcLines: [],
    lrcActiveIdx: -1,
    lrcTrackId: null,
    lrcOffset: 0,
    lrcIsEstimated: false,
    lrcLoadedDuration: 0,
    lrcBaseLines: [],
    lrcStageNodes: [],
    lrcDrawerNodes: [],
    lrcTapSyncMode: false,
    lrcSyncAnchors: [],
    engagedSentForIndex: -1,
    completeSentForIndex: -1,
    trackStartTime: 0,
    homeData: null,
    ymLanding: null,
    ymStationId: 'user:onyourwave',
    waveSettings: {
        station: 'user:onyourwave',
        stationLabel: 'Моя волна',
        diversity: 'default',
        mood_energy: 'all',
        language: 'any',
    },
    activeWave: {
        mode: 'station',
        station: 'user:onyourwave',
        label: 'Моя волна',
        seedTrack: null,
        artistName: '',
        artistId: '',
    },
    library: { likes: [], playlists: [], history: [] },
    likedSet: new Set(),
    dislikedSet: new Set(),
    offlineSet: new Set(),
    offlineDownloadingSet: new Set(),
    offlineData: { tracks: [], count: 0, total_bytes: 0, folder: '', can_open_folder: false },
    offlineBatch: { active: false, done: 0, total: 0, failed: 0, label: '', cancel: false },
    likedAlbums: [],
    likedAlbumSet: new Set(),
    albumCache: {},
    trackStatsCache: {},
    customCovers: {},
    activeAlbumId: null,
    activeArtistId: null,
    activeArtistName: '',
    dynamicRgb: '0, 245, 212',
    queue: [],
    currentIndex: -1,
    shuffle: false,
    repeatMode: 'off',
    autoplayWave: true,
    waveSource: 'ytm',
    isLoadingWave: false,
    pendingAutoPlayNext: false,
    ymPlaylists: [],
    ymPlaylistsLoaded: false,
    playlistTrackMap: {},
    drawerMode: null,
    activePlaylistId: null,
    pendingTrackForPlaylist: null,
    retryCountForCurrent: 0,
    viewTrackList: [],
    trackLists: {},
    trackListSeq: 0,
    isSeeking: false,
    wfDesktopBars: [],
    wfMobileBars: [],
    wfStageBars: [],
    stageOpen: false,
    lyricRevealMode: true,
    playedIds: new Set(),
    shuffleBag: [],
    playedSinceBatch: 0,
    batchSize: 10,
    batchTriggerAfter: 5,
    lastVolume: 0.9,
    userPaused: false,
    lastKnownPos: 0,
    lastKnownTrackId: '',
    needsReconnectOnPlay: false,
};

const audio = document.getElementById('audio');
const preloadAudio = document.getElementById('preload-audio');

const volSlider = document.getElementById('vol-slider');
audio.volume = 0.9;

['np-cover', 'fs-cover', 'stage-cover'].forEach(id => {
    const el = document.getElementById(id);
    if (el) { el.src = DEFAULT_COVER; el.onerror = function () { window.riftImgErr(this); }; }
});

try {
    const savedPlayed = JSON.parse(localStorage.getItem('rift_played_ids') || '[]');
    if (Array.isArray(savedPlayed)) savedPlayed.slice(-250).forEach(id => state.playedIds.add(id));
} catch (e) {}

function markTrackPlayed(trackId) {
    if (!trackId) return;
    state.playedIds.add(trackId);
    if (state.playedIds.size > 260) {
        const arr = Array.from(state.playedIds).slice(-220);
        state.playedIds = new Set(arr);
    }
    try {
        localStorage.setItem('rift_played_ids', JSON.stringify(Array.from(state.playedIds)));
    } catch (e) {}
}

function getExcludeCsv() {
    const combined = new Set([...state.playedIds, ...state.dislikedSet]);
    state.queue.forEach(t => { if (t?.id) combined.add(t.id); });
    return Array.from(combined).slice(-140).join(',');
}

function rebuildShuffleBag() {
    const indices = [];
    for (let i = 0; i < state.queue.length; i++) {
        if (i === state.currentIndex) continue;
        const t = state.queue[i];
        if (t && !state.playedIds.has(t.id) && !state.dislikedSet.has(t.id)) indices.push(i);
    }
    // Fisher-Yates shuffle
    for (let i = indices.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [indices[i], indices[j]] = [indices[j], indices[i]];
    }
    state.shuffleBag = indices;
}

function esc(s) {
    return String(s ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function fmtTime(sec) {
    if (!sec || isNaN(sec) || !isFinite(sec)) return '0:00';
    const m = Math.floor(sec / 60);
    const s = Math.floor(sec % 60).toString().padStart(2, '0');
    return `${m}:${s}`;
}

function fmtTrackDur(sec) {
    const n = Number(sec || 0);
    if (!n || isNaN(n) || !isFinite(n) || n <= 0) return '—';
    return fmtTime(n);
}

function toast(msg, warn = false) {
    const stack = document.getElementById('toast-stack');
    const el = document.createElement('div');
    el.className = 'toast' + (warn ? ' warn' : '');
    el.textContent = msg;
    stack.appendChild(el);
    setTimeout(() => {
        el.classList.add('leaving');
        setTimeout(() => el.remove(), 280);
    }, 3100);
}

function getCurrentTrack() {
    return state.currentIndex >= 0 && state.currentIndex < state.queue.length
        ? state.queue[state.currentIndex]
        : null;
}

let currentPerfPreset = localStorage.getItem('rift_perf_preset_v1') === 'performance' ? 'performance' : 'quality';

function isPerfMode() {
    return currentPerfPreset === 'performance';
}

function triggerWarp() {
    if (isPerfMode()) return;
    const el = document.getElementById('warp-overlay');
    if (!el) return;
    el.classList.add('active');
    setTimeout(() => el.classList.remove('active'), 300);
}

function animateCoverSwap() {
    if (isPerfMode()) return;
    ['np-cover', 'stage-cover', 'fs-cover'].forEach(id => {
        const el = document.getElementById(id);
        if (!el) return;
        el.classList.remove('cover-swap-anim');
        void el.offsetWidth;
        el.classList.add('cover-swap-anim');
    });
}

function animateViewTransition() {
    if (isPerfMode()) return;
    const main = document.getElementById('main-content');
    if (!main) return;
    main.classList.remove('view-enter');
    void main.offsetWidth;
    main.classList.add('view-enter');
}

function triggerHeartPop(el) {
    if (!el || isPerfMode()) return;
    el.classList.remove('heart-pop');
    void el.offsetWidth;
    el.classList.add('heart-pop');
}

function extractDominantColor(coverUrl) {
    if (isPerfMode() || !coverUrl || coverUrl.startsWith('data:')) {
        state.dynamicRgb = '0, 245, 212';
        document.documentElement.style.setProperty('--dynamic-rgb', state.dynamicRgb);
        return;
    }
    const img = new Image();
    img.crossOrigin = 'anonymous';
    img.onload = () => {
        try {
            const canvas = document.createElement('canvas');
            canvas.width = 24;
            canvas.height = 24;
            const ctx = canvas.getContext('2d');
            ctx.drawImage(img, 0, 0, 24, 24);
            const data = ctx.getImageData(0, 0, 24, 24).data;
            let r = 0, g = 0, b = 0, weightSum = 0;
            for (let i = 0; i < data.length; i += 4) {
                const pr = data[i], pg = data[i + 1], pb = data[i + 2];
                const max = Math.max(pr, pg, pb);
                const min = Math.min(pr, pg, pb);
                const sat = max === 0 ? 0 : (max - min) / max;
                const bright = max / 255;
                if (bright < 0.14 || bright > 0.94) continue;
                const w = 0.25 + sat * 2.2;
                r += pr * w; g += pg * w; b += pb * w;
                weightSum += w;
            }
            if (weightSum > 0) {
                const fr = Math.min(240, Math.max(35, Math.round(r / weightSum)));
                const fg = Math.min(240, Math.max(35, Math.round(g / weightSum)));
                const fb = Math.min(240, Math.max(35, Math.round(b / weightSum)));
                state.dynamicRgb = `${fr}, ${fg}, ${fb}`;
                document.documentElement.style.setProperty('--dynamic-rgb', state.dynamicRgb);
                pushPlayerStateToIsland();
            }
        } catch (e) {}
    };
    img.src = coverUrl.startsWith("/api/img_proxy") ? coverUrl : `/api/img_proxy?url=${encodeURIComponent(coverUrl.startsWith("//") ? "https:" + coverUrl : coverUrl)}`;
}

function hashSeed(str) {
    let h = 2166136261;
    for (let i = 0; i < str.length; i++) {
        h ^= str.charCodeAt(i);
        h = Math.imul(h, 16777619);
    }
    return h >>> 0;
}

function buildWaveformPair(_seedStr) {
    ['waveform-desktop', 'waveform-mobile', 'waveform-stage'].forEach(id => {
        const el = document.getElementById(id);
        if (!el || el.querySelector('.prog-track')) return;
        el.innerHTML = '<div class="prog-track"><div class="prog-buf"></div><div class="prog-fill"></div><div class="prog-thumb"></div></div>';
    });
    paintBuffered(0);
}

function _visibleWaveformIds() {
    if (state.stageOpen) return ['waveform-stage'];
    if (document.getElementById('fs-player')?.classList.contains('open')) return ['waveform-mobile'];
    return ['waveform-desktop'];
}

function paintWaveform(ratio, allBars = false) {
    const clamped = Math.max(0, Math.min(1, ratio || 0));
    const scaleStr = `scaleX(${clamped.toFixed(4)})`;
    const pctStr = (clamped * 100).toFixed(2) + '%';
    const ids = allBars ? ['waveform-desktop', 'waveform-mobile', 'waveform-stage'] : _visibleWaveformIds();
    for (const id of ids) {
        const el = document.getElementById(id);
        if (!el) continue;
        const fill = el.querySelector('.prog-fill');
        if (fill) fill.style.transform = scaleStr;
        if (allBars || state.isSeeking || el.matches(':hover')) {
            const thumb = el.querySelector('.prog-thumb');
            if (thumb) thumb.style.left = pctStr;
        }
    }
}

function paintBuffered(ratio) {
    const clamped = Math.max(0, Math.min(1, ratio || 0));
    const scaleStr = `scaleX(${clamped.toFixed(4)})`;
    for (const id of _visibleWaveformIds()) {
        const el = document.getElementById(id);
        const buf = el?.querySelector('.prog-buf');
        if (buf) buf.style.transform = scaleStr;
    }
}

function bindWaveformInteractions(container) {
    if (!container) return;
    container.addEventListener('pointerenter', () => {
        if (audio.duration && isFinite(audio.duration)) {
            const pctStr = (Math.max(0, Math.min(1, (audio.currentTime || 0) / audio.duration)) * 100).toFixed(2) + '%';
            const thumb = container.querySelector('.prog-thumb');
            if (thumb) thumb.style.left = pctStr;
        }
    });
    const getRatio = (e) => {
        const rect = container.getBoundingClientRect();
        const x = e.touches ? e.touches[0].clientX : e.clientX;
        return Math.max(0, Math.min(1, (x - rect.left) / rect.width));
    };
    container.addEventListener('pointerdown', (e) => {
        if (!audio.duration || isNaN(audio.duration)) return;
        state.isSeeking = true;
        container.classList.add('seeking');
        container.setPointerCapture?.(e.pointerId);
        const r = getRatio(e);
        audio.currentTime = r * audio.duration;
        paintWaveform(r);
        updateTimeLabels(audio.currentTime, audio.duration);
        pushPlayerStateToIsland();
    });
    container.addEventListener('pointermove', (e) => {
        if (state.isSeeking && audio.duration && !isNaN(audio.duration)) {
            const r = getRatio(e);
            audio.currentTime = r * audio.duration;
            paintWaveform(r);
            updateTimeLabels(audio.currentTime, audio.duration);
        }
    });
    const endSeek = () => {
        state.isSeeking = false;
        container.classList.remove('seeking');
    };
    container.addEventListener('pointerup', endSeek);
    container.addEventListener('pointercancel', endSeek);
}

window.addEventListener('pointerup', () => { state.isSeeking = false; });
buildWaveformPair('rift-boot');
bindWaveformInteractions(document.getElementById('waveform-desktop'));
bindWaveformInteractions(document.getElementById('waveform-mobile'));
bindWaveformInteractions(document.getElementById('waveform-stage'));

function updateTimeLabels(cur, dur) {
    document.getElementById('time-cur').textContent = fmtTime(cur);
    document.getElementById('fs-time-cur').textContent = fmtTime(cur);
    const stc = document.getElementById('stage-time-cur');
    if (stc) stc.textContent = fmtTime(cur);
    if (dur && !isNaN(dur) && isFinite(dur)) {
        document.getElementById('time-tot').textContent = fmtTime(dur);
        document.getElementById('fs-time-tot').textContent = fmtTime(dur);
        const stt = document.getElementById('stage-time-tot');
        if (stt) stt.textContent = fmtTime(dur);
    }
}

function buildStreamUrl(track, refresh = false) {
    const params = new URLSearchParams();
    if (refresh) params.set('refresh', '1');
    if (state.audioQuality && state.audioQuality !== 'auto') params.set('q', state.audioQuality);
    if ((track.source === 'sc' || track.source === 'free') && track.webpage_url) params.set('url', track.webpage_url);
    const qs = params.toString() ? `?${params.toString()}` : '';
    return `/api/stream/${encodeURIComponent(track.id)}${qs}`;
}

function sendTasteSignal(track, eventType) {
    if (!track || !track.id || track.source === 'radio' || track.source === 'local') return;
    fetch('/api/taste/signal', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ track, event: eventType }),
    }).catch(() => {});
}

function setPlayingState(isPlaying) {
    document.body.classList.toggle('is-playing', isPlaying);
    ['d', 'm', 'fs', 'st'].forEach(p => {
        const pl = document.getElementById(`${p}-icon-play`);
        const ps = document.getElementById(`${p}-icon-pause`);
        if (pl) pl.style.display = isPlaying ? 'none' : 'block';
        if (ps) ps.style.display = isPlaying ? 'block' : 'none';
    });
}

function updateLikeIcons() {
    const t = getCurrentTrack();
    const isLiked = t && state.likedSet.has(t.id);
    const isDisliked = t && state.dislikedSet.has(t.id);
    ['btn-np-like', 'btn-fs-like', 'btn-stage-like'].forEach(id => {
        const btn = document.getElementById(id);
        if (!btn) return;
        btn.classList.toggle('liked', Boolean(isLiked));
        const svg = btn.querySelector('svg');
        if (svg) svg.setAttribute('fill', isLiked ? 'currentColor' : 'none');
    });
    ['btn-np-dislike', 'btn-fs-dislike', 'btn-stage-dislike'].forEach(id => {
        const btn = document.getElementById(id);
        if (!btn) return;
        btn.classList.toggle('disliked', Boolean(isDisliked));
        const svg = btn.querySelector('svg');
        if (svg) svg.setAttribute('fill', isDisliked ? 'currentColor' : 'none');
    });
}

function playQueue(tracks, startIndex = 0, waveSrc = null, keepActiveWave = false) {
    if (!tracks || !tracks.length) return;
    const safeStart = Math.max(0, Math.min(tracks.length - 1, startIndex || 0));
    const startTrack = tracks[safeStart];
    if (waveSrc) state.waveSource = waveSrc;
    else { const s = startTrack?.source; state.waveSource = s === 'sc' ? 'sc' : (s === 'ym' && state.ymEnabled ? 'ym' : 'ytm'); }
    if (!keepActiveWave) {
        // При ручном запуске трека/артиста/плейлиста сбрасываем старую волну,
        // чтобы продолжение подбиралось под текущую музыку!
        state.activeWave = {
            mode: 'auto',
            station: state.waveSettings.station || 'user:onyourwave',
            label: '',
            seedTrack: startTrack ? { ...startTrack } : null,
            artistName: startTrack?.artist || '',
            artistId: startTrack?.artist_id || '',
        };
    }
    state.queue = tracks.map(t => ({ ...t }));
    state.playedSinceBatch = 0;
    state.pendingAutoPlayNext = false;
    state.currentIndex = -1;
    playIndex(safeStart);
    rebuildShuffleBag();
}

function registerTrackList(tracks, key = null) {
    const listKey = key || `tl_${++state.trackListSeq}`;
    state.trackLists[listKey] = Array.isArray(tracks) ? tracks.map(t => ({ ...t })) : [];
    // Ограничиваем словарь чтобы не росла память при долгой работе
    const keys = Object.keys(state.trackLists);
    if (keys.length > 14) {
        for (const k of keys) {
            if (k.startsWith('tl_') && k !== listKey) {
                delete state.trackLists[k];
                if (Object.keys(state.trackLists).length <= 10) break;
            }
        }
    }
    return listKey;
}

function getTrackFromList(key, idx) {
    const list = state.trackLists[key];
    if (!list || idx < 0 || idx >= list.length) return null;
    return list[idx];
}

function playFromList(key, idx = 0, waveSrc = null) {
    const list = state.trackLists[key];
    if (!list || !list.length) return;
    const safeIdx = Math.max(0, Math.min(list.length - 1, idx));
    const _s = list[safeIdx]?.source; const autoSrc = waveSrc || (_s === 'sc' ? 'sc' : (_s === 'ym' && state.ymEnabled ? 'ym' : 'ytm'));
    playQueue(list, safeIdx, autoSrc);
}

function playFromCurrentView(idx) {
    if (!state.viewTrackList.length) return;
    playQueue(state.viewTrackList, idx);
}

function playTasteMixTrack(idx = 0) {
    const list = (state.trackLists.taste_home && state.trackLists.taste_home.length)
        ? state.trackLists.taste_home
        : ((state.tasteMixTracks && state.tasteMixTracks.length)
            ? state.tasteMixTracks
            : (state.tasteMix?.tracks || []));
    if (!list.length) {
        launchSmartWave();
        return;
    }
    const safeIdx = Math.max(0, Math.min(list.length - 1, idx));
    const waveSrc = list[safeIdx]?.source === 'ym' && state.ymEnabled ? 'ym' : 'ytm';
    playQueue(list, safeIdx, waveSrc);
}

function openArtistFromTrack(artistId, artistName) {
    const cleanName = String(artistName || '').split(/,|&|feat\.|ft\./i)[0].trim();
    if (artistId && (String(artistId).startsWith('ym_') || String(artistId).startsWith('sc_'))) {
        openArtistView(artistId, cleanName);
        return;
    }
    if (cleanName) {
        openArtistByName(cleanName, state.ymEnabled ? 'ym' : 'ytm');
        return;
    }
    if (artistId) openArtistView(artistId, cleanName);
}

async function playIndex(idx, isRetry = false) {
    if (idx < 0 || idx >= state.queue.length) return;

    // Если пользователь переключил предыдущий трек раньше 10 секунд — фиксируем skip для Taste Engine
    if (!isRetry && state.currentIndex >= 0 && state.currentIndex !== idx) {
        const prevT = getCurrentTrack();
        if (prevT && prevT.source !== 'radio' && audio.currentTime > 0.5 && audio.currentTime < 15 && state.engagedSentForIndex !== state.currentIndex) {
            sendTasteSignal(prevT, 'skip');
        }
    }

    state.currentIndex = idx;
    if (!isRetry) {
        state.retryCountForCurrent = 0;
        state.engagedSentForIndex = -1;
        state.completeSentForIndex = -1;
        state.trackStartTime = Date.now();
    }

    const track = state.queue[idx];
    state.userPaused = false;
    state.needsReconnectOnPlay = false;
    state.lastKnownTrackId = track.id || '';
    if (!isRetry) state.lastKnownPos = 0;
    document.body.classList.toggle('playing-ym', track.source === 'ym');
    document.body.classList.toggle('playing-sc', track.source === 'sc');
    document.body.classList.toggle('playing-free', track.source === 'free');

    if (!isRetry) {
        triggerWarp();
        buildWaveformPair(`${track.id}-${track.title}`);
        paintWaveform(0);
        state.tasteMixDirty = true;
        const _sigTid = track.id;
        setTimeout(() => { if (getCurrentTrack()?.id === _sigTid) sendTasteSignal(track, 'play'); }, 450);
    }

    if (!isRetry && track.source !== 'radio') {
        markTrackPlayed(track.id);
        state.playedSinceBatch++;
        state.shuffleBag = state.shuffleBag.filter(i => i !== idx && !state.playedIds.has(state.queue[i]?.id));
        // Подрезаем старый хвост очереди в бесконечной Волне, чтобы память JS не росла бесконечно
        if (state.currentIndex > 55 && state.queue.length > 75) {
            const dropN = 25;
            state.queue.splice(0, dropN);
            state.currentIndex -= dropN;
            state.shuffleBag = state.shuffleBag.map(i => i - dropN).filter(i => i >= 0);
        }
        const albKeys = Object.keys(state.albumCache);
        if (albKeys.length > 60) {
            for (const ak of albKeys.slice(0, albKeys.length - 45)) {
                if (!state.likedAlbumSet.has(ak)) delete state.albumCache[ak];
            }
        }
    }

    const cover = coverImgSrc(track.cover, track.id);
    ['np-cover', 'fs-cover', 'stage-cover'].forEach(id => {
        const el = document.getElementById(id);
        if (el) {
            el.dataset.riftFb = '';
            el.dataset.rawSrc = track.cover || '';
            el.dataset.tid = track.id || '';
            el.src = cover;
        }
    });
    if (!isRetry) animateCoverSwap();
    document.getElementById('np-title').textContent = track.title;
    document.getElementById('np-artist').textContent = track.artist;
    document.getElementById('fs-title').textContent = track.title;
    document.getElementById('fs-artist').textContent = track.artist;
    document.getElementById('stage-title').textContent = track.title;
    document.getElementById('stage-artist').textContent = track.artist;
    const sp = document.getElementById('stage-source-pill');
    if (sp) {
        const bm = badgeMeta(track.source);
        sp.textContent = `RIFT · ${bm.text} · LIVE LYRICS`;
    }
    const isOffNow = isTrackOffline(track.id);
    document.getElementById('np-status').textContent = isOffNow
        ? 'Офлайн · Локальный файл'
        : (isRetry
            ? 'Повторное подключение...'
            : (track.source === 'free' ? 'Без VPN · Загрузка MP3...' : (track.source === 'ym' ? 'Яндекс Музыка · Загрузка 320 кбит/с...' : (track.source === 'sc' ? 'SoundCloud · Загрузка потока...' : 'Подключаем поток...'))));

    // 1. ПРИОРИТЕТ №1 — запускаем аудиопоток МГНОВЕННО до всех фоновых запросов!
    ensureEqAudioGraph();
    audio.loop = (state.repeatMode === 'one');
    audio.src = buildStreamUrl(track, isRetry);
    audio.load();
    audio.play().catch(() => {});

    updateTimeLabels(0, track.duration || 0);
    updateLikeIcons();
    updateCurrentOfflineIcon();
    highlightActiveTrackRows();
    updateMediaSession(track);
    pushPlayerStateToIsland(true);

    if (state.drawerMode === 'queue') renderQueueDrawer();
    if (state.drawerMode === 'lyrics' || state.stageOpen) scheduleLyricsLoad(track);

    // 2. Второстепенные задачи (история, доминантный цвет, статистика, префетч) разносим,
    //    чтобы не забивать HTTP-соединения и 4-поточный ЦП в первую секунду старта трека!
    const _startedTid = track.id;
    setTimeout(() => {
        if (getCurrentTrack()?.id !== _startedTid) return;
        recordHistory(track);
        extractDominantColor(track.cover);
    }, 320);
    loadCurrentTrackStats(track);
    prefetchNextTrack(1400);

    // Держим постоянный запас минимум из 5 треков впереди — работает одинаково при пропусках,
    // полном прослушивании и коротких выдачах по 1-3 трека!
    if (state.autoplayWave && state.repeatMode === 'off' && track.source !== 'radio' && track.source !== 'local') {
        const remainingAhead = countRemainingAhead();
        if (remainingAhead < 5) {
            state.playedSinceBatch = 0;
            appendWaveTracks(track, false, state.batchSize);
        }
    }
}

function countRemainingAhead() {
    if (state.shuffle) {
        return state.shuffleBag.filter(i => {
            const ct = state.queue[i];
            return ct && i !== state.currentIndex && !state.dislikedSet.has(ct.id);
        }).length;
    }
    let cnt = 0;
    for (let i = state.currentIndex + 1; i < state.queue.length; i++) {
        const ct = state.queue[i];
        if (ct && !state.dislikedSet.has(ct.id)) cnt++;
    }
    return cnt;
}

let _prefetchTimer = null;
const _warmedMetaIds = new Set();

function warmTrackMetaOnPress(listKey, idx) {
    const t = getTrackFromList(listKey, idx);
    if (!t || !t.id || t.source === 'radio' || t.source === 'local' || isTrackOffline(t.id)) return;
    if (_warmedMetaIds.has(t.id)) return;
    _warmedMetaIds.add(t.id);
    if (_warmedMetaIds.size > 80) {
        const first = _warmedMetaIds.values().next().value;
        if (first) _warmedMetaIds.delete(first);
    }
    const params = new URLSearchParams({ meta_only: '1' });
    if ((t.source === 'sc' || t.source === 'free') && t.webpage_url) params.set('url', t.webpage_url);
    fetch(`/api/prefetch/${encodeURIComponent(t.id)}?${params.toString()}`, { method: 'POST' }).catch(() => {});
}

function hoverPrefetchTrack(_track) {}

function getUpcomingTracks(count = 2) {
    const out = [];
    const seen = new Set();
    const cur = getCurrentTrack();
    if (cur?.id) seen.add(cur.id);

    if (state.shuffle && state.shuffleBag.length) {
        for (let i = state.shuffleBag.length - 1; i >= 0 && out.length < count; i--) {
            const t = state.queue[state.shuffleBag[i]];
            if (t && t.id && !seen.has(t.id) && !state.dislikedSet.has(t.id)) {
                seen.add(t.id);
                out.push(t);
            }
        }
    }
    for (let i = state.currentIndex + 1; i < state.queue.length && out.length < count; i++) {
        const t = state.queue[i];
        if (t && t.id && !seen.has(t.id) && !state.dislikedSet.has(t.id)) {
            seen.add(t.id);
            out.push(t);
        }
    }
    return out;
}

async function prefetchNextTrack(delayMs = 1200) {
    clearTimeout(_prefetchTimer);
    const curIdx = state.currentIndex;
    _prefetchTimer = setTimeout(() => {
        if (state.currentIndex !== curIdx) return;
        const upcoming = getUpcomingTracks(2).filter(
            t => t && t.id && t.source !== 'radio' && t.source !== 'local' && !isTrackOffline(t.id)
        );
        if (!upcoming.length) return;
        const perf = isPerfMode();
        const items = upcoming.map((t, i) => ({
            id: t.id,
            url: ((t.source === 'sc' || t.source === 'free') && t.webpage_url) ? t.webpage_url : '',
            // 1-й следующий трек — качаем аудио-байты заранее (мгновенный старт!), 2-й — греем только URL!
            meta_only: perf ? true : (i > 0),
        }));
        fetch('/api/prefetch/batch', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ tracks: items, quality: state.audioQuality || 'auto' }),
        }).catch(() => {});
    }, Math.max(300, delayMs));
}

let _smoothProgTimer = null;

function stopSmoothProgressLoop() {
    if (_smoothProgTimer) {
        clearInterval(_smoothProgTimer);
        _smoothProgTimer = null;
    }
}

function startSmoothProgressLoop() {
    if (_smoothProgTimer || isPerfMode()) return;
    // 160ms (~6 FPS) — плавный GPU-прогресс и точный караоке-такт с минимальной нагрузкой на 4-поточный ЦП!
    _smoothProgTimer = setInterval(() => {
        if (isPerfMode() || audio.paused || document.hidden) {
            stopSmoothProgressLoop();
            return;
        }
        const cur = audio.currentTime || 0;
        const dur = audio.duration || 0;
        if (!state.isSeeking && dur > 0 && isFinite(dur)) {
            const t = getCurrentTrack();
            if (!t || t.source !== 'radio') {
                paintWaveform(cur / dur);
            }
        }
        if (state.stageOpen || state.drawerMode === 'lyrics') {
            syncKaraokeLyrics(cur);
        }
    }, 160);
}

let _stallWatchdogTimer = null;
let _stallWatchTimeAtArm = -1;
let _reconnectBackoffTimer = null;

function clearStallWatchdog() {
    if (_stallWatchdogTimer) {
        clearTimeout(_stallWatchdogTimer);
        _stallWatchdogTimer = null;
    }
    _stallWatchTimeAtArm = -1;
}

function recordClientNetDiag(stage, reason, recovered = false) {
    const t = getCurrentTrack();
    const now = new Date();
    const pad = n => String(n).padStart(2, '0');
    const entry = {
        time_str: `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`,
        track_id: t?.id || '',
        source: t?.source || 'net',
        stage,
        reason: String(reason || '').slice(0, 150),
        recovered: Boolean(recovered),
    };
    state.netDiagLog.unshift(entry);
    if (state.netDiagLog.length > 25) state.netDiagLog.length = 25;
}

function getQualityDisplayTag(source) {
    const q = state.audioQuality || 'auto';
    if (q !== 'auto') return `${q}k`;
    return source === 'ym' ? '320k' : '';
}

function armStallWatchdog(reasonLabel = 'Буферизация...') {
    if (state.userPaused || audio.paused || !audio.src) return;
    const t = getCurrentTrack();
    if (!t || t.source === 'local' || isTrackOffline(t.id)) return;
    if (_stallWatchdogTimer) return;
    _stallWatchTimeAtArm = Number(audio.currentTime || 0);
    const armedTrackId = t.id;
    _stallWatchdogTimer = setTimeout(() => {
        _stallWatchdogTimer = null;
        if (state.userPaused || audio.paused) return;
        const curT = getCurrentTrack();
        if (!curT || curT.id !== armedTrackId) return;
        const curPos = Number(audio.currentTime || 0);
        // Если время воспроизведения сдвинулось — поток уже ожил
        if (curPos - _stallWatchTimeAtArm > 0.35) return;
        recoverInterruptedStream('Зависание буферизации (сеть / VPN)', curPos || state.lastKnownPos || 0);
    }, 9000);
}

function describeMediaError() {
    const err = audio.error;
    if (!err) return 'Обрыв соединения (сеть / VPN)';
    if (err.code === 2) return 'Сбой сети / VPN (MEDIA_ERR_NETWORK)';
    if (err.code === 3) return 'Обрыв потока при декодировании';
    if (err.code === 4) return 'Источник отклонил поток или истекла ссылка';
    return `Ошибка потока (код ${err.code})`;
}

function recoverInterruptedStream(reasonText, targetPos = null) {
    const track = getCurrentTrack();
    if (!track || state.userPaused) return;
    clearStallWatchdog();
    clearTimeout(_reconnectBackoffTimer);

    const savedPos = targetPos != null
        ? Math.max(0, Number(targetPos))
        : ((state.lastKnownTrackId === track.id) ? Math.max(0, Number(state.lastKnownPos || audio.currentTime || 0)) : Math.max(0, Number(audio.currentTime || 0)));

    if (state.retryCountForCurrent < 3) {
        state.retryCountForCurrent++;
        const attempt = state.retryCountForCurrent;
        const delay = attempt === 1 ? 500 : (attempt === 2 ? 1200 : 2200);
        const posStr = savedPos >= 1 ? ` с ${fmtTime(savedPos)}` : '';
        const st = document.getElementById('np-status');
        if (st) st.textContent = `Восстановление (${attempt}/3)${posStr}...`;
        recordClientNetDiag('reconnect', `${reasonText} → попытка ${attempt}/3${posStr}`, true);
        if (attempt === 1) {
            toast(`Переподключаю «${track.title}» (${attempt}/3)...`, true);
        }
        const expectedTrackId = track.id;
        _reconnectBackoffTimer = setTimeout(() => {
            if (state.userPaused) return;
            const cur = getCurrentTrack();
            if (!cur || cur.id !== expectedTrackId) return;
            // На 2-й и 3-й попытке принудительно обновляем ссылку потока (refresh=1) и возвращаемся на ту же секунду!
            reconnectCurrentTrackAtPos(savedPos, attempt >= 2);
        }, delay);
        return;
    }

    recordClientNetDiag('failed', `${track.title}: ${reasonText} (3/3 не удалось)`, false);
    const st = document.getElementById('np-status');
    if (st) st.textContent = `Сбой: ${reasonText}`;
    toast(`Не удалось восстановить «${track.title}» (${reasonText}) — пропускаю`, true);
    _reconnectBackoffTimer = setTimeout(() => {
        if (!state.userPaused) nextTrack();
    }, 1000);
}

audio.addEventListener('playing', () => {
    clearStallWatchdog();
    state.retryCountForCurrent = 0;
    setPlayingState(true);
    startSmoothProgressLoop();
    prefetchNextTrack(600);
    const t = getCurrentTrack();
    if (!t) return;
    const st = document.getElementById('np-status');
    const waveSuffix = state.activeWave?.label ? ` · ${state.activeWave.label}` : '';
    const qTag = getQualityDisplayTag(t.source);
    const qSuffix = qTag ? ` · ${qTag}` : '';
    if (t.source === 'local') st.textContent = 'Офлайн-папка · Локальный файл';
    else if (isTrackOffline(t.id)) st.textContent = `Офлайн · ${badgeMeta(t.source).text}${waveSuffix}`;
    else if (t.source === 'free') st.textContent = `Без VPN · MP3${waveSuffix}`;
    else if (t.source === 'ym') st.textContent = `Яндекс Музыка${qSuffix}${waveSuffix}`;
    else if (t.source === 'sc') st.textContent = `SoundCloud${qSuffix}${waveSuffix}`;
    else st.textContent = `YouTube Music${qSuffix}${waveSuffix}`;
});
audio.addEventListener('progress', () => {
    try {
        if (audio.duration && audio.buffered && audio.buffered.length) {
            const end = audio.buffered.end(audio.buffered.length - 1);
            paintBuffered(end / audio.duration);
        }
    } catch (e) {}
});
audio.addEventListener('waiting', () => {
    document.getElementById('np-status').textContent = 'Буферизация...';
    armStallWatchdog('waiting');
});
audio.addEventListener('stalled', () => {
    if (!audio.paused && !state.userPaused) {
        document.getElementById('np-status').textContent = 'Ожидание сети...';
        armStallWatchdog('stalled');
    }
});
audio.addEventListener('pause', () => {
    clearStallWatchdog();
    setPlayingState(false);
    stopSmoothProgressLoop();
});
audio.addEventListener('timeupdate', () => {
    const cur = audio.currentTime || 0;
    const dur = audio.duration || 0;
    const t = getCurrentTrack();
    if (_stallWatchdogTimer && cur - _stallWatchTimeAtArm > 0.25) {
        clearStallWatchdog();
    }
    if (t && cur > 0.2) {
        state.lastKnownTrackId = t.id;
        state.lastKnownPos = cur;
    }

    // Сигналы Taste Engine: engaged (>= 28с или 40%) и complete (>= 80%)
    if (t && t.source !== 'radio') {
        if (state.engagedSentForIndex !== state.currentIndex && (cur >= 28 || (dur > 20 && cur / dur >= 0.4))) {
            state.engagedSentForIndex = state.currentIndex;
            sendTasteSignal(t, 'engaged');
        }
        if (state.completeSentForIndex !== state.currentIndex && dur > 20 && cur / dur >= 0.75) {
            state.completeSentForIndex = state.currentIndex;
            sendTasteSignal(t, 'complete');
        }
    }

    // Синхронизация прыгающего караоке-текста LRCLIB
    syncKaraokeLyrics(cur);

    if (state.isSeeking) return;
    if (t && t.source === 'radio') {
        document.getElementById('time-cur').textContent = 'LIVE';
        document.getElementById('time-tot').textContent = '∞';
        document.getElementById('fs-time-cur').textContent = 'LIVE';
        document.getElementById('fs-time-tot').textContent = '∞';
        paintWaveform(((cur % 8) / 8));
        return;
    }
    updateTimeLabels(cur, dur);
    if (dur && !isNaN(dur) && isFinite(dur)) paintWaveform(cur / dur);
});
audio.addEventListener('ended', () => {
    if (state.repeatMode === 'one') {
        audio.currentTime = 0;
        audio.play().catch(() => {
            if (state.currentIndex >= 0) playIndex(state.currentIndex, true);
        });
        return;
    }
    nextTrack();
});
audio.addEventListener('error', () => {
    const track = getCurrentTrack();
    if (!track) return;
    clearStallWatchdog();
    // Если трек стоит на паузе (например, экран заблокировали/разблокировали на телефоне) —
    // НЕ пропускаем и не сбрасываем его! Просто переподключим поток при снятии с паузы.
    if (state.userPaused) {
        state.needsReconnectOnPlay = true;
        return;
    }
    const reason = describeMediaError();
    recoverInterruptedStream(reason);
});

function reconnectCurrentTrackAtPos(targetSec = 0, forceRefresh = false) {
    const t = getCurrentTrack();
    if (!t) return;
    clearStallWatchdog();
    const seekSec = Math.max(0, Number(targetSec || 0));
    state.needsReconnectOnPlay = false;
    state.userPaused = false;
    audio.src = buildStreamUrl(t, Boolean(forceRefresh));
    audio.load();
    const restorePos = () => {
        if (seekSec > 0.5 && audio.duration && isFinite(audio.duration)) {
            audio.currentTime = Math.min(seekSec, Math.max(0, audio.duration - 0.5));
        }
        audio.play().catch(() => {});
    };
    if (seekSec > 0.5) {
        audio.addEventListener('loadedmetadata', restorePos, { once: true });
    } else {
        audio.play().catch(() => {});
    }
}

function resumeOrReconnectPlayback() {
    state.userPaused = false;
    const t = getCurrentTrack();
    if (!audio.src) {
        if (state.queue.length) playIndex(Math.max(0, state.currentIndex));
        else launchSmartWave();
        return;
    }
    try {
        if (eqState.ctx && eqState.ctx.state === 'suspended') {
            eqState.ctx.resume().catch(() => {});
        }
    } catch (e) {}

    const savedPos = (t && state.lastKnownTrackId === t.id) ? (state.lastKnownPos || audio.currentTime || 0) : (audio.currentTime || 0);
    if (state.needsReconnectOnPlay || audio.error || audio.readyState === 0) {
        reconnectCurrentTrackAtPos(savedPos);
        return;
    }
    const p = audio.play();
    if (p && typeof p.catch === 'function') {
        p.catch(() => {
            if (!state.userPaused) reconnectCurrentTrackAtPos(savedPos);
        });
    }
}

function togglePlay() {
    if (!audio.src) {
        if (state.queue.length) playIndex(0);
        else launchSmartWave();
        return;
    }
    if (audio.paused) {
        resumeOrReconnectPlayback();
    } else {
        state.userPaused = true;
        const t = getCurrentTrack();
        if (t && audio.currentTime > 0) {
            state.lastKnownTrackId = t.id;
            state.lastKnownPos = audio.currentTime;
        }
        audio.pause();
    }
}

function nextTrack() {
    if (!state.queue.length) {
        if (state.autoplayWave) launchSmartWave();
        return;
    }
    if (state.shuffle) {
        let nextIdx = -1;
        while (state.shuffleBag.length) {
            const cand = state.shuffleBag.pop();
            const ct = state.queue[cand];
            if (ct && cand !== state.currentIndex && !state.dislikedSet.has(ct.id) && !state.playedIds.has(ct.id)) {
                nextIdx = cand;
                break;
            }
        }
        if (nextIdx === -1) {
            rebuildShuffleBag();
            while (state.shuffleBag.length) {
                const cand = state.shuffleBag.pop();
                const ct = state.queue[cand];
                if (ct && cand !== state.currentIndex && !state.dislikedSet.has(ct.id)) {
                    nextIdx = cand;
                    break;
                }
            }
        }
        if (nextIdx !== -1) {
            playIndex(nextIdx);
            return;
        }
        // Повтор очереди имеет приоритет над автоподбором Волны!
        if (state.repeatMode === 'all') {
            state.queue.forEach(t => state.playedIds.delete(t.id));
            rebuildShuffleBag();
            if (state.shuffleBag.length) {
                playIndex(state.shuffleBag.pop());
            } else {
                const firstOk = state.queue.findIndex(t => t && !state.dislikedSet.has(t.id));
                if (firstOk >= 0) playIndex(firstOk);
            }
            return;
        }
        if (state.autoplayWave) {
            const st = document.getElementById('np-status');
            if (st) st.textContent = 'Подбираю следующие треки...';
            appendWaveTracks(getCurrentTrack(), true, state.batchSize);
            return;
        }
        return;
    }

    // Обычный порядок: ищем следующий недизлайкнутый трек в очереди
    let nextIdx = -1;
    for (let i = state.currentIndex + 1; i < state.queue.length; i++) {
        const ct = state.queue[i];
        if (ct && !state.dislikedSet.has(ct.id)) {
            nextIdx = i;
            break;
        }
    }
    if (nextIdx !== -1) {
        playIndex(nextIdx);
    } else if (state.repeatMode === 'all') {
        // Повтор очереди строго зацикливает текущую очередь с начала!
        const firstOk = state.queue.findIndex(t => t && !state.dislikedSet.has(t.id));
        if (firstOk >= 0) playIndex(firstOk);
    } else if (state.autoplayWave) {
        const st = document.getElementById('np-status');
        if (st) st.textContent = 'Подбираю следующие треки...';
        appendWaveTracks(getCurrentTrack(), true, state.batchSize);
    }
}

function prevTrack() {
    if (audio.currentTime > 4) { audio.currentTime = 0; return; }
    if (state.currentIndex > 0) {
        playIndex(state.currentIndex - 1);
    } else if (state.repeatMode === 'all' && state.queue.length > 1) {
        playIndex(state.queue.length - 1);
    }
}

function toggleShuffle() {
    state.shuffle = !state.shuffle;
    document.getElementById('btn-shuffle').classList.toggle('active', state.shuffle);
    document.getElementById('fs-shuffle').classList.toggle('active', state.shuffle);
    document.getElementById('stage-shuffle')?.classList.toggle('active', state.shuffle);
    if (state.shuffle) rebuildShuffleBag();
    toast(state.shuffle ? 'Рандом без повторов включён' : 'Перемешивание выключено');
}

function repeatIconSvg(mode, size = 16) {
    if (mode === 'one') {
        // Иконка повтора ОДНОГО трека с чёткой цифрой 1
        return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="17 1 21 5 17 9"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><polyline points="7 23 3 19 7 15"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/><path d="M11 10h1.5v5"/><path d="M10.8 15h3.2"/></svg>`;
    }
    if (mode === 'all') {
        // Иконка повтора ВСЕЙ ОЧЕРЕДИ (стрелки + индикатор-точка под ними)
        return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="17 2 21 6 17 10"/><path d="M3 11V9a3 3 0 0 1 3-3h15"/><polyline points="7 20 3 16 7 12"/><path d="M21 13v0a3 3 0 0 1-3 3H3"/><circle cx="12" cy="21.5" r="1.6" fill="currentColor" stroke="none"/></svg>`;
    }
    // Иконка когда повтор ВЫКЛЮЧЕН (перечёркнутая / приглушённая)
    return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="17 2 21 6 17 10"/><path d="M8.5 6H21"/><path d="M3 11V9a4 4 0 0 1 1.2-2.8"/><polyline points="7 22 3 18 7 14"/><path d="M15.5 18H3"/><path d="M21 13v2a4 4 0 0 1-1.2 2.8"/><line x1="2.5" y1="2.5" x2="21.5" y2="21.5"/></svg>`;
}

function renderRepeatButtons() {
    const mode = state.repeatMode || 'off';
    const titles = {
        off: 'Повтор выключен (нажми для повтора очереди)',
        all: 'Повтор очереди (нажми для повтора одного трека)',
        one: 'Повтор трека — 1 (нажми чтобы выключить)',
    };
    const targets = [
        ['btn-repeat', 17],
        ['fs-repeat', 21],
        ['stage-repeat', 19],
    ];
    for (const [id, sz] of targets) {
        const el = document.getElementById(id);
        if (!el) continue;
        el.classList.remove('active', 'repeat-off', 'repeat-all', 'repeat-one');
        el.classList.add(`repeat-${mode}`);
        if (mode !== 'off') el.classList.add('active');
        el.title = titles[mode] || titles.off;
        el.innerHTML = repeatIconSvg(mode, sz);
    }
    audio.loop = (mode === 'one');
}

function toggleRepeat() {
    const order = ['off', 'all', 'one'];
    state.repeatMode = order[(order.indexOf(state.repeatMode) + 1) % order.length];
    try { localStorage.setItem('rift_repeat_mode', state.repeatMode); } catch (e) {}
    renderRepeatButtons();
    toast({ off: 'Повтор выключен', all: 'Повтор очереди включён', one: 'Повтор трека (1) включён' }[state.repeatMode]);
}

function toggleMute() {
    if (audio.muted || audio.volume === 0) {
        audio.muted = false;
        audio.volume = state.lastVolume || 0.9;
        volSlider.value = audio.volume;
    } else {
        state.lastVolume = audio.volume;
        audio.muted = true;
    }
    syncVolumeIcon();
    pushPlayerStateToIsland(true);
}

function syncVolumeIcon() {
    const muted = audio.muted || audio.volume === 0;
    document.getElementById('vol-icon-on').style.display = muted ? 'none' : 'block';
    document.getElementById('vol-icon-off').style.display = muted ? 'block' : 'none';
}

volSlider.addEventListener('input', () => {
    audio.muted = false;
    audio.volume = parseFloat(volSlider.value);
    state.lastVolume = audio.volume;
    syncVolumeIcon();
    pushPlayerStateToIsland(true);
});

function updateMediaSession(track) {
    // На Android медиасессией и щипками наушников (Galaxy Buds 3 / AVRCP) управляет нативный RiftPlaybackService
    if (isAndroidApp || !('mediaSession' in navigator)) return;
    navigator.mediaSession.metadata = new MediaMetadata({
        title: track.title,
        artist: track.artist,
        album: track.album || 'Rift',
        artwork: track.cover ? [{ src: track.cover, sizes: '512x512', type: 'image/jpeg' }] : [],
    });
    navigator.mediaSession.setActionHandler('play', () => audio.play().catch(() => {}));
    navigator.mediaSession.setActionHandler('pause', () => audio.pause());
    navigator.mediaSession.setActionHandler('previoustrack', () => prevTrack());
    navigator.mediaSession.setActionHandler('nexttrack', () => nextTrack());
    try {
        navigator.mediaSession.setActionHandler('seekto', (d) => {
            if (d.seekTime != null && audio.duration) audio.currentTime = d.seekTime;
        });
    } catch (e) {}
}

window.addEventListener('keydown', (e) => {
    const tag = (e.target.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || e.target.isContentEditable) return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.code === 'Space') { e.preventDefault(); togglePlay(); }
    else if (e.code === 'ArrowRight') {
        e.preventDefault();
        if (e.shiftKey) nextTrack();
        else if (audio.duration) audio.currentTime = Math.min(audio.duration, audio.currentTime + 5);
    } else if (e.code === 'ArrowLeft') {
        e.preventDefault();
        if (e.shiftKey) prevTrack();
        else audio.currentTime = Math.max(0, audio.currentTime - 5);
    } else if (e.code === 'KeyM') toggleMute();
    else if (e.code === 'KeyL') toggleYmStage();
    else if (e.code === 'KeyE') openEqModal();
    else if (e.code === 'KeyD') toggleCurrentDislike();
    else if (e.code === 'Escape' || e.key === 'Escape') {
        closeTrackMenu();
        closeDrawer();
        closeYmStage();
        closeModal('modal-eq');
        closeModal('modal-settings');
        closeModal('modal-wave-tuner');
        closeModal('modal-wifi-sync');
        closeModal('modal-import-url');
        closeModal('modal-create-pl');
        closeModal('modal-add-pl');
        closeModal('modal-custom-cover');
    }
});

const WAVE_DIVERSITY_OPTS = [
    ['default',  '⚖️ Любимое + новое'],
    ['discover', '✨ Незнакомое'],
    ['favorite', '❤️ Любимое'],
    ['popular',  '🔥 Популярное'],
];
const WAVE_MOOD_OPTS = [
    ['all',    'Любое'],
    ['active', '⚡ Бодрое'],
    ['fun',    '🎉 Весёлое'],
    ['calm',   '🌙 Спокойное'],
    ['sad',    '🌧 Грустное'],
];
const WAVE_LANG_OPTS = [
    ['any',         'Любой'],
    ['russian',     '🇷🇺 Русский'],
    ['not-russian', '🌍 Иностранный'],
];
const WAVE_STATION_OPTS = [
    ['user:onyourwave',     '🌊 Моя волна'],
    ['activity:workout',    '🏋️ Тренировка'],
    ['activity:work',       '💻 Работа / Учёба'],
    ['activity:driving',    '🚗 В дороге'],
    ['activity:party',      '🪩 Вечеринка'],
    ['activity:wake-up',    '☀️ Проснуться'],
    ['activity:fall-asleep','💤 Заснуть'],
    ['genre:rusrap',        '🎤 Русский рэп'],
    ['genre:rap',           '🎧 Хип-хоп / Рэп'],
    ['genre:rock',          '🎸 Рок'],
    ['genre:alternative',   '⚡ Альтернатива'],
    ['genre:electronics',   '🎛 Электроника'],
    ['genre:pop',           '✨ Поп'],
    ['genre:indie',         '🌿 Инди'],
    ['genre:metal',         '🤘 Метал'],
    ['epoch:nineties',      '📼 90-е'],
    ['epoch:twothousands',  '💿 2000-е'],
    ['epoch:twothousandtens','📱 2010-е'],
];

try {
    const savedWs = JSON.parse(localStorage.getItem('rift_wave_settings_v7') || 'null');
    if (savedWs && typeof savedWs === 'object') {
        Object.assign(state.waveSettings, savedWs);
    }
} catch (e) {}

function saveWaveSettings() {
    try { localStorage.setItem('rift_wave_settings_v7', JSON.stringify(state.waveSettings)); } catch (e) {}
}

function describeWaveSettings() {
    const ws = state.waveSettings;
    const parts = [ws.stationLabel || 'Моя волна'];
    const divMap = { discover: 'Незнакомое', favorite: 'Любимое', popular: 'Популярное' };
    const moodMap = { active: 'Бодрое', fun: 'Весёлое', calm: 'Спокойное', sad: 'Грустное' };
    const langMap = { russian: 'Русский', 'not-russian': 'Иностранный' };
    if (divMap[ws.diversity]) parts.push(divMap[ws.diversity]);
    if (moodMap[ws.mood_energy]) parts.push(moodMap[ws.mood_energy]);
    if (langMap[ws.language]) parts.push(langMap[ws.language]);
    return parts.join(' · ');
}

function renderWaveTunerUi() {
    const ws = state.waveSettings;
    const dBox = document.getElementById('wt-diversity-pills');
    const mBox = document.getElementById('wt-mood-pills');
    const lBox = document.getElementById('wt-lang-pills');
    const sBox = document.getElementById('wt-station-pills');
    const desc = document.getElementById('wt-active-desc');
    if (desc) desc.textContent = describeWaveSettings();

    if (dBox) dBox.innerHTML = WAVE_DIVERSITY_OPTS.map(([id, lbl]) =>
        `<button class="wt-pill ${ws.diversity === id ? 'active' : ''}" onclick="setWaveOpt('diversity','${id}')">${lbl}</button>`
    ).join('');
    if (mBox) mBox.innerHTML = WAVE_MOOD_OPTS.map(([id, lbl]) =>
        `<button class="wt-pill ${ws.mood_energy === id ? 'active' : ''}" onclick="setWaveOpt('mood_energy','${id}')">${lbl}</button>`
    ).join('');
    if (lBox) lBox.innerHTML = WAVE_LANG_OPTS.map(([id, lbl]) =>
        `<button class="wt-pill ${ws.language === id ? 'active' : ''}" onclick="setWaveOpt('language','${id}')">${lbl}</button>`
    ).join('');
    if (sBox) sBox.innerHTML = WAVE_STATION_OPTS.map(([id, lbl]) =>
        `<button class="wt-pill ${ws.station === id ? 'active' : ''}" onclick="setWaveStationOpt('${id}','${esc(lbl.replace(/^\S+\s+/, ''))}')">${lbl}</button>`
    ).join('');

    const cur = getCurrentTrack();
    const curBox = document.getElementById('wt-current-seed-btns');
    if (curBox) {
        if (cur) {
            curBox.innerHTML = `
                <button class="btn-primary ym" style="padding:8px 14px;font-size:12.5px;" onclick="closeModal('modal-wave-tuner'); launchWaveByCurrentTrack()">🌊 По треку: ${esc(cur.title.slice(0, 26))}</button>
                <button class="btn-ghost" style="padding:8px 14px;font-size:12.5px;border-color:rgba(255,204,0,0.45);color:var(--ym-accent);" onclick="closeModal('modal-wave-tuner'); launchWaveByCurrentArtist()">🎤 По артисту: ${esc(cur.artist.slice(0, 26))}</button>
            `;
        } else {
            curBox.innerHTML = '';
        }
    }
}

function openWaveTunerModal() {
    renderWaveTunerUi();
    document.getElementById('modal-wave-tuner').classList.add('open');
}

function setWaveOpt(key, val) {
    state.waveSettings[key] = val;
    saveWaveSettings();
    renderWaveTunerUi();
}

function setWaveStationOpt(stationId, label) {
    state.waveSettings.station = stationId;
    state.waveSettings.stationLabel = label;
    saveWaveSettings();
    renderWaveTunerUi();
}

function resetWaveSettings() {
    state.waveSettings = {
        station: 'user:onyourwave',
        stationLabel: 'Моя волна',
        diversity: 'default',
        mood_energy: 'all',
        language: 'any',
    };
    saveWaveSettings();
    renderWaveTunerUi();
}

function applyAndLaunchTunedWave() {
    closeModal('modal-wave-tuner');
    state.tasteMixDirty = true;
    launchSmartWave();
    if (state.view === 'home') loadTasteMixSection(true);
}

function quickLaunchWavePreset(patch) {
    Object.assign(state.waveSettings, patch);
    saveWaveSettings();
    state.tasteMixDirty = true;
    launchSmartWave();
    if (state.view === 'home') renderHomeView();
}

function launchSmartWave() {
    if (state.ymEnabled) launchYmWave();
    else launchWave();
}

async function launchYmWave() {
    const ws = state.waveSettings;
    const label = describeWaveSettings();
    toast(`Запускаю «${label}»...`);
    try {
        const params = new URLSearchParams({
            station: ws.station || 'user:onyourwave',
            diversity: ws.diversity || 'default',
            mood_energy: ws.mood_energy || 'all',
            language: ws.language || 'any',
            limit: String(state.batchSize),
            exclude: getExcludeCsv(),
        });
        const res = await fetch(`/api/ym/wave?${params.toString()}`);
        const data = await res.json();
        if (data.tracks && data.tracks.length) {
            state.activeWave = {
                mode: 'station',
                station: ws.station || 'user:onyourwave',
                label,
                seedTrack: null,
                artistName: '',
                artistId: '',
            };
            playQueue(data.tracks, 0, 'ym', true);
            toast(`${label} · ${data.tracks.length} свежих треков`);
        } else {
            toast(data.error || 'Не удалось запустить Мою волну ЯМ', true);
        }
    } catch (e) {
        toast('Ошибка сети при запуске Моей волны', true);
    }
}

async function launchWave(seedTrack = null) {
    const ws = state.waveSettings;
    const label = seedTrack ? `Волна по треку: ${seedTrack.title}` : describeWaveSettings();
    toast(`Подбираю 10 треков (${label})...`);
    try {
        const params = new URLSearchParams({
            diversity: ws.diversity || 'default',
            mood_energy: ws.mood_energy || 'all',
            language: ws.language || 'any',
            limit: String(state.batchSize),
            exclude: getExcludeCsv(),
        });
        if (seedTrack) {
            params.set('seed', seedTrack.id);
            params.set('q', `${seedTrack.artist} ${seedTrack.title}`);
        }
        const res = await fetch(`/api/wave?${params.toString()}`);
        const data = await res.json();
        if (data.tracks && data.tracks.length) {
            state.activeWave = {
                mode: seedTrack ? 'track' : 'station',
                station: ws.station || 'user:onyourwave',
                label,
                seedTrack,
                artistName: '',
                artistId: '',
            };
            playQueue(data.tracks, 0, 'ytm', true);
            toast(`${label} · ${data.tracks.length} треков`);
        } else {
            toast(data.error || 'Не удалось запустить Волну', true);
        }
    } catch (e) {
        toast('Ошибка сети при запуске Волны', true);
    }
}

async function launchWaveByTrack(track) {
    if (!track) return;
    const ws = state.waveSettings;
    toast(`Моя волна по песне «${track.title}»...`);
    try {
        const params = new URLSearchParams({
            track_id: track.id || '',
            title: track.title || '',
            artist: track.artist || '',
            diversity: ws.diversity || 'default',
            mood_energy: ws.mood_energy || 'all',
            language: ws.language || 'any',
            limit: String(state.batchSize),
            exclude: getExcludeCsv(),
        });
        const res = await fetch(`/api/wave/track?${params.toString()}`);
        const data = await res.json();
        if (data.tracks && data.tracks.length) {
            state.activeWave = {
                mode: 'track',
                station: data.station || '',
                label: data.label || `Волна по треку: ${track.title}`,
                seedTrack: track,
                artistName: '',
                artistId: '',
            };
            playQueue(data.tracks, 0, data.source === 'sc' ? 'sc' : (data.source === 'ym' ? 'ym' : 'ytm'), true);
            toast(`${state.activeWave.label} · ${data.tracks.length} треков`);
        } else {
            toast(data.error || 'Не удалось запустить волну по треку', true);
        }
    } catch (e) {
        toast('Ошибка запуска волны по треку', true);
    }
}

async function launchWaveByArtist(artistName, artistId = '') {
    const cleanName = String(artistName || '').trim();
    if (!cleanName && !artistId) return;
    const ws = state.waveSettings;
    const primary = cleanName.split(/,|&|feat\.|ft\./i)[0].trim() || cleanName;
    toast(`Моя волна по исполнителю «${primary}»...`);
    try {
        const params = new URLSearchParams({
            artist: primary,
            artist_id: artistId || '',
            diversity: ws.diversity || 'default',
            mood_energy: ws.mood_energy || 'all',
            language: ws.language || 'any',
            limit: String(state.batchSize),
            exclude: getExcludeCsv(),
        });
        const res = await fetch(`/api/wave/artist?${params.toString()}`);
        const data = await res.json();
        if (data.tracks && data.tracks.length) {
            state.activeWave = {
                mode: 'artist',
                station: data.station || '',
                label: data.label || `Волна по артисту: ${primary}`,
                seedTrack: null,
                artistName: primary,
                artistId: data.artist_id || artistId || '',
            };
            playQueue(data.tracks, 0, data.source === 'ym' ? 'ym' : 'ytm', true);
            toast(`${state.activeWave.label} · ${data.tracks.length} треков`);
        } else {
            toast(data.error || 'Не удалось запустить волну по артисту', true);
        }
    } catch (e) {
        toast('Ошибка запуска волны по исполнителю', true);
    }
}

function launchWaveByCurrentTrack() {
    const t = getCurrentTrack();
    if (!t) return toast('Сначала включите любой трек', true);
    launchWaveByTrack(t);
}

function launchWaveByCurrentArtist() {
    const t = getCurrentTrack();
    if (!t) return toast('Сначала включите любой трек', true);
    launchWaveByArtist(t.artist, t.artist_id || '');
}

function launchWaveByInput(kind) {
    const inp = document.getElementById('wt-seed-input');
    const val = (inp?.value || '').trim();
    if (!val) return toast('Введите название песни или имя артиста', true);
    closeModal('modal-wave-tuner');
    if (kind === 'artist') {
        launchWaveByArtist(val, '');
    } else {
        launchWaveByTrack({ id: '', title: val, artist: '' });
    }
}

async function fetchWaveCandidatesByUrl(url) {
    try {
        const res = await fetch(url);
        if (!res.ok) return [];
        const data = await res.json();
        return Array.isArray(data.tracks) ? data.tracks : [];
    } catch (e) {
        return [];
    }
}

async function appendWaveTracks(seedTrack, autoPlayNext = false, batchLimit = 10) {
    if (autoPlayNext) {
        state.pendingAutoPlayNext = true;
    }
    if (state.isLoadingWave) {
        // Не теряем запрос на переход к следующему треку — он сработает сразу по завершении текущей загрузки!
        return;
    }
    state.isLoadingWave = true;

    try {
        const ws = state.waveSettings;
        const aw = state.activeWave || { mode: 'auto', station: ws.station || 'user:onyourwave' };
        const effectiveSeed = seedTrack || getCurrentTrack() || state.queue[state.queue.length - 1] || null;
        const lastId = effectiveSeed?.id || state.queue[state.queue.length - 1]?.id || '';
        const strictExclude = getExcludeCsv();
        // Мягкий exclude: только текущая очередь + дизлайки (без 260 старых playedIds из localStorage)
        const softExcludeSet = new Set([...state.dislikedSet]);
        state.queue.forEach(t => { if (t?.id) softExcludeSet.add(t.id); });
        const softExclude = Array.from(softExcludeSet).slice(-140).join(',');

        const existingQueueIds = new Set(state.queue.map(t => t.id));
        const newIndices = [];

        const absorbTracks = (tracksList, allowPreviouslyPlayed = false) => {
            let added = 0;
            for (const t of tracksList || []) {
                if (!t || !t.id) continue;
                if (state.dislikedSet.has(t.id)) continue;
                if (existingQueueIds.has(t.id)) continue;
                if (!allowPreviouslyPlayed && state.playedIds.has(t.id)) continue;
                const newIdx = state.queue.length;
                state.queue.push(t);
                existingQueueIds.add(t.id);
                newIndices.push(newIdx);
                added++;
            }
            return added;
        };

        // Формируем каскад источников:
        // 1) Основной контекст (волна по треку / артисту / SC / ЯМ / YTM)
        // 2) Автоматическое расширение на общую Мою волну ЯМ или YTM-радио по последнему треку,
        //    если по конкретному артисту/песне вернулось мало треков (например, 0–3 штуки)
        const buildUrls = (exclCsv) => {
            const urls = [];
            if (aw.mode === 'track' && (aw.seedTrack || effectiveSeed)) {
                const st = aw.seedTrack || effectiveSeed;
                urls.push(`/api/wave/track?${new URLSearchParams({
                    track_id: st.id || '', title: st.title || '', artist: st.artist || '',
                    diversity: ws.diversity || 'default', mood_energy: ws.mood_energy || 'all',
                    language: ws.language || 'any', queue: lastId, limit: String(batchLimit), exclude: exclCsv,
                }).toString()}`);
            } else if (aw.mode === 'artist' && (aw.artistName || aw.artistId)) {
                urls.push(`/api/wave/artist?${new URLSearchParams({
                    artist: aw.artistName || '', artist_id: aw.artistId || '',
                    diversity: ws.diversity || 'default', mood_energy: ws.mood_energy || 'all',
                    language: ws.language || 'any', queue: lastId, limit: String(batchLimit), exclude: exclCsv,
                }).toString()}`);
            } else if (state.waveSource === 'sc' && effectiveSeed && String(effectiveSeed.id || '').startsWith('sc_')) {
                urls.push(`/api/wave/track?${new URLSearchParams({
                    track_id: effectiveSeed.id, title: effectiveSeed.title || '', artist: effectiveSeed.artist || '',
                    limit: String(batchLimit), exclude: exclCsv,
                }).toString()}`);
            } else if (aw.mode === 'auto' && effectiveSeed) {
                urls.push(`/api/wave/track?${new URLSearchParams({
                    track_id: effectiveSeed.id || '', title: effectiveSeed.title || '', artist: effectiveSeed.artist || '',
                    diversity: ws.diversity || 'default', mood_energy: ws.mood_energy || 'all',
                    language: ws.language || 'any', queue: lastId, limit: String(batchLimit), exclude: exclCsv,
                }).toString()}`);
            }

            // Фолбэк 1: Моя волна ЯМ (если подключена)
            if (state.ymEnabled) {
                urls.push(`/api/ym/wave?${new URLSearchParams({
                    station: (aw.mode === 'station' && aw.station) ? aw.station : (ws.station || 'user:onyourwave'),
                    diversity: ws.diversity || 'default', mood_energy: ws.mood_energy || 'all',
                    language: ws.language || 'any', queue: lastId, limit: String(batchLimit), exclude: exclCsv,
                }).toString()}`);
            }

            // Фолбэк 2: YTM-волна по последнему треку (работает всегда без токена!)
            const ytmParams = new URLSearchParams({
                diversity: ws.diversity || 'default', mood_energy: ws.mood_energy || 'all',
                language: ws.language || 'any', limit: String(batchLimit), exclude: exclCsv,
            });
            if (effectiveSeed) {
                ytmParams.set('seed', effectiveSeed.id || '');
                ytmParams.set('q', `${effectiveSeed.artist || ''} ${effectiveSeed.title || ''}`.trim());
            }
            urls.push(`/api/wave?${ytmParams.toString()}`);
            return Array.from(new Set(urls));
        };

        // Проход 1: строгий отбор (только треки, которых не было в playedIds)
        const collectedFallbackPool = [];
        for (const u of buildUrls(strictExclude)) {
            const tracks = await fetchWaveCandidatesByUrl(u);
            if (tracks.length) collectedFallbackPool.push(...tracks);
            absorbTracks(tracks, false);
            if (newIndices.length >= Math.min(5, batchLimit)) break;
        }

        // Проход 2: если старая история playedIds отсекла вообще всё — берём треки из уже собранных,
        // которых нет в текущей очереди и дизлайках!
        if (newIndices.length === 0 && collectedFallbackPool.length > 0) {
            absorbTracks(collectedFallbackPool, true);
        }

        // Проход 3: если всё ещё 0 — повторяем запрос с мягким exclude (только текущая очередь + дизлайки)
        if (newIndices.length === 0) {
            for (const u of buildUrls(softExclude)) {
                const tracks = await fetchWaveCandidatesByUrl(u);
                absorbTracks(tracks, true);
                if (newIndices.length > 0) break;
            }
        }

        if (newIndices.length > 0) {
            const bagAdd = [...newIndices];
            for (let i = bagAdd.length - 1; i > 0; i--) {
                const j = Math.floor(Math.random() * (i + 1));
                [bagAdd[i], bagAdd[j]] = [bagAdd[j], bagAdd[i]];
            }
            state.shuffleBag.unshift(...bagAdd);
            if (state.drawerMode === 'queue') renderQueueDrawer();
            prefetchNextTrack();
        }
    } catch (e) {
    } finally {
        const shouldAutoPlay = state.pendingAutoPlayNext;
        state.pendingAutoPlayNext = false;
        state.isLoadingWave = false;

        if (shouldAutoPlay) {
            let nextIdx = -1;
            if (state.shuffle) {
                while (state.shuffleBag.length) {
                    const cand = state.shuffleBag.pop();
                    const ct = state.queue[cand];
                    if (ct && cand !== state.currentIndex && !state.dislikedSet.has(ct.id)) {
                        nextIdx = cand;
                        break;
                    }
                }
            }
            if (nextIdx === -1) {
                for (let i = state.currentIndex + 1; i < state.queue.length; i++) {
                    const ct = state.queue[i];
                    if (ct && !state.dislikedSet.has(ct.id)) {
                        nextIdx = i;
                        break;
                    }
                }
            }
            // Последняя страховка: если сеть временно недоступна и новых треков не пришло,
            // переходим на следующий доступный трек в очереди по кругу вместо мёртвой паузы
            if (nextIdx === -1 && state.queue.length > 1) {
                for (let step = 1; step < state.queue.length; step++) {
                    const cand = (state.currentIndex + step) % state.queue.length;
                    const ct = state.queue[cand];
                    if (ct && !state.dislikedSet.has(ct.id)) {
                        nextIdx = cand;
                        break;
                    }
                }
            }
            if (nextIdx !== -1) {
                playIndex(nextIdx);
            } else {
                toast('Не удалось подгрузить следующие треки — проверь сеть', true);
            }
        }
    }
}

async function checkYmStatus() {
    try {
        const res = await fetch('/api/sources/status');
        const data = await res.json();
        state.ymEnabled = Boolean(data.ym?.enabled);
        state.ymPlaylistsLoaded = false;
        state.ymAccount = data.ym?.account || '';

        const sec = document.getElementById('ym-sidebar-section');
        sec.classList.toggle('visible', state.ymEnabled);
        if (state.ymAccount) document.getElementById('ym-account-tag').textContent = state.ymAccount;

        const waveBtn = document.getElementById('topbar-wave-btn');
        waveBtn.classList.toggle('ym-ready', state.ymEnabled);
        document.getElementById('topbar-wave-label').textContent = state.ymEnabled ? 'Моя волна' : 'Умная волна';
    } catch (e) {}
}

async function openYmLikesView(reset = true) {
    state.view = 'ym_likes';
    setActiveNav('ym-likes');
    const main = document.getElementById('main-content');
    if (reset) {
        state.ymLikesPage = 0;
        state.ymLikesTracks = [];
        main.innerHTML = renderSkeletons('tracks');
    }
    try {
        const res = await fetch(`/api/ym/likes?page=${state.ymLikesPage}`);
        const data = await res.json();
        if (data.error) throw new Error(data.error);
        state.ymLikesTracks = reset ? (data.tracks || []) : state.ymLikesTracks.concat(data.tracks || []);
        state.ymLikesHasMore = Boolean(data.has_more);
        main.innerHTML = `
            <div class="detail-hero">
                <div class="detail-cover ym-grad">
                    <svg width="68" height="68" viewBox="0 0 24 24" fill="currentColor"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
                </div>
                <div class="detail-meta">
                    <div class="detail-type ym">Яндекс Музыка · 320 кбит/с</div>
                    <h1 class="detail-title">Любимые ЯМ</h1>
                    <div class="detail-sub">Загружено ${state.ymLikesTracks.length}${data.total ? ' из ' + data.total : ''} треков</div>
                    <div class="detail-actions">
                        ${state.ymLikesTracks.length ? `<button class="btn-primary ym" onclick="playFromCurrentView(0)">▶ Слушать</button><button class="btn-ghost" onclick="downloadCurrentViewOffline('Любимые ЯМ')">⬇ Скачать всё</button>` : ''}
                        <button class="btn-ghost" onclick="launchYmWave()">Моя волна</button>
                    </div>
                </div>
            </div>
            ${renderTrackListHtml(state.ymLikesTracks)}
            ${state.ymLikesHasMore ? `<button class="load-more-btn" onclick="state.ymLikesPage++; openYmLikesView(false)">Загрузить ещё треки ЯМ</button>` : ''}
        `;
    } catch (e) {
        main.innerHTML = `<div class="empty-box"><strong>Не удалось загрузить Любимые ЯМ</strong>${esc(e.message)}</div>`;
    }
}

async function openYmPlaylistsView() {
    state.view = 'ym_playlists';
    setActiveNav('ym-playlists');
    const main = document.getElementById('main-content');
    main.innerHTML = renderSkeletons('cards');
    try {
        const res = await fetch('/api/ym/playlists');
        const data = await res.json();
        if (data.error) throw new Error(data.error);
        const pls = data.playlists || [];
        main.innerHTML = `
            <div class="section-head" style="margin-top:0;">
                <h1 class="section-title" style="font-size:26px;">Плейлисты Яндекс Музыки</h1>
            </div>
            ${pls.length ? `<div class="cards-grid">${pls.map(p => `
                <div class="media-card" onclick="openYmPlaylistDetail('${esc(p.kind)}', '${esc(p.title)}', true)">
                    <div class="media-card-img-wrap">
                        <img class="media-card-img" src="${esc(coverImgSrc(p.cover))}" onerror="riftImgErr(this)" loading="lazy" alt="">
                    </div>
                    <div class="media-card-title">${esc(p.title)}</div>
                    <div class="media-card-sub">${p.track_count} треков · ЯМ</div>
                </div>
            `).join('')}</div>` : '<div class="empty-box"><strong>Плейлистов пока нет</strong></div>'}
        `;
    } catch (e) {
        main.innerHTML = `<div class="empty-box"><strong>Ошибка плейлистов ЯМ</strong>${esc(e.message)}</div>`;
    }
}

async function openYmPlaylistDetail(kind, title, reset = true) {
    state.view = 'ym_playlist_detail';
    state.ymPlKind = kind;
    state.ymPlTitle = title;
    setActiveNav('ym-playlists');
    const main = document.getElementById('main-content');
    if (reset) {
        state.ymPlPage = 0;
        state.ymPlTracks = [];
        main.innerHTML = renderSkeletons('tracks');
    }
    try {
        const res = await fetch(`/api/ym/playlist/${encodeURIComponent(kind)}?page=${state.ymPlPage}`);
        const data = await res.json();
        if (data.error) throw new Error(data.error);
        state.ymPlTracks = reset ? (data.tracks || []) : state.ymPlTracks.concat(data.tracks || []);
        state.ymPlHasMore = Boolean(data.has_more);
        const cover = coverImgSrc(state.ymPlTracks.find(t => t.cover)?.cover);
        main.innerHTML = `
            <div class="detail-hero">
                <img class="detail-cover" src="${esc(cover)}" onerror="riftImgErr(this)" alt="">
                <div class="detail-meta">
                    <div class="detail-type ym">Плейлист Яндекс Музыки</div>
                    <h1 class="detail-title">${esc(data.title || title)}</h1>
                    <div class="detail-sub">${state.ymPlTracks.length}${data.total ? ' из ' + data.total : ''} треков</div>
                    <div class="detail-actions">
                        ${state.ymPlTracks.length ? `<button class="btn-primary ym" onclick="playFromCurrentView(0)">▶ Слушать</button><button class="btn-ghost" onclick="downloadCurrentViewOffline('${esc(data.title || title)}')">⬇ Скачать всё</button>` : ''}
                        <button class="btn-ghost" onclick="openYmPlaylistsView()">← Все плейлисты ЯМ</button>
                    </div>
                </div>
            </div>
            ${renderTrackListHtml(state.ymPlTracks)}
            ${state.ymPlHasMore ? `<button class="load-more-btn" onclick="state.ymPlPage++; openYmPlaylistDetail(state.ymPlKind, state.ymPlTitle, false)">Загрузить ещё</button>` : ''}
        `;
    } catch (e) {
        main.innerHTML = `<div class="empty-box"><strong>Ошибка плейлиста ЯМ</strong>${esc(e.message)}</div>`;
    }
}


async function launchYmStation(stationId, label = 'Волна ЯМ') {
    state.ymStationId = stationId;
    state.waveSettings.station = stationId;
    state.waveSettings.stationLabel = label;
    saveWaveSettings();
    await launchYmWave();
}

async function openYmChartView() {
    state.view = 'ym_chart';
    setActiveNav('ym-chart');
    const main = document.getElementById('main-content');
    main.innerHTML = renderSkeletons('tracks');
    try {
        const res = await fetch('/api/ym/chart');
        const data = await res.json();
        if (data.error) throw new Error(data.error);
        main.innerHTML = `
            <div class="detail-hero">
                <div class="detail-cover ym-grad" style="font-size:44px;font-weight:900;">TOP</div>
                <div class="detail-meta">
                    <div class="detail-type ym">Яндекс Музыка · 320 кбит/с</div>
                    <h1 class="detail-title">Чарт Яндекс Музыки</h1>
                    <div class="detail-sub">${(data.tracks || []).length} главных треков прямо сейчас</div>
                    <div class="detail-actions">
                        ${data.tracks?.length ? `<button class="btn-primary ym" onclick="playFromCurrentView(0)">▶ Слушать чарт</button>` : ''}
                        <button class="btn-ghost" onclick="launchYmWave()">Моя волна</button>
                    </div>
                </div>
            </div>
            ${renderTrackListHtml(data.tracks || [])}
        `;
    } catch (e) {
        main.innerHTML = `<div class="empty-box"><strong>Ошибка чарта ЯМ</strong>${esc(e.message)}</div>`;
    }
}

async function openYmExtPlaylist(uid, kind, title) {
    state.view = 'ym_ext_pl';
    setActiveNav('ym-playlists');
    const main = document.getElementById('main-content');
    main.innerHTML = renderSkeletons('tracks');
    try {
        const res = await fetch(`/api/ym/playlist_ext/${encodeURIComponent(uid)}/${encodeURIComponent(kind)}`);
        const data = await res.json();
        if (data.error) throw new Error(data.error);
        const cov = coverImgSrc(data.cover || (data.tracks || []).find(t => t.cover)?.cover);
        main.innerHTML = `
            <div class="detail-hero">
                <img class="detail-cover" src="${esc(cov)}" onerror="riftImgErr(this)" alt="">
                <div class="detail-meta">
                    <div class="detail-type ym">Подборка Яндекс Музыки · 320 кбит/с</div>
                    <h1 class="detail-title">${esc(data.title || title)}</h1>
                    <div class="detail-sub">${esc(data.description || '')}${data.description ? ' · ' : ''}${(data.tracks || []).length} треков</div>
                    <div class="detail-actions">
                        ${data.tracks?.length ? `<button class="btn-primary ym" onclick="playFromCurrentView(0)">▶ Слушать</button>` : ''}
                        <button class="btn-ghost" onclick="navigate('home')">← На главную</button>
                    </div>
                </div>
            </div>
            ${renderTrackListHtml(data.tracks || [])}
        `;
    } catch (e) {
        main.innerHTML = `<div class="empty-box"><strong>Ошибка подборки ЯМ</strong>${esc(e.message)}</div>`;
    }
}

async function loadYmLandingHome() {
    const box = document.getElementById('ym-landing-home');
    if (!box || !state.ymEnabled) return;
    if (!state.ymLanding) {
        try {
            const res = await fetch('/api/ym/landing');
            state.ymLanding = await res.json();
        } catch (e) {
            state.ymLanding = { playlists: [], chart: [] };
        }
    }
    if (state.view !== 'home') return;
    const ld = state.ymLanding;
    let html = '';
    if (ld.playlists?.length) {
        html += `
            <div class="section-head">
                <h2 class="section-title">Подборки Яндекс Музыки</h2>
                <span class="section-sub">Плейлист дня · Дежавю · Премьера · Тайник</span>
            </div>
            <div class="cards-grid">
                ${ld.playlists.slice(0, 6).map(p => `
                    <div class="media-card" onclick="openYmExtPlaylist('${esc(p.uid)}', '${esc(p.kind)}', '${esc(p.title)}')">
                        <div class="media-card-img-wrap">
                            <img class="media-card-img" src="${esc(coverImgSrc(p.cover))}" onerror="riftImgErr(this)" loading="lazy" alt="">
                            <button class="card-play-fab" style="background:var(--ym-accent);color:#09090d;"><svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg></button>
                        </div>
                        <div class="media-card-title">${esc(p.title)}</div>
                        <div class="media-card-sub">${esc(p.description || (p.track_count + ' треков · ЯМ'))}</div>
                    </div>
                `).join('')}
            </div>
        `;
    }
    if (ld.chart?.length) {
        registerTrackList(ld.chart, 'ym_chart_home_full');
        html += `
            <div class="section-head">
                <h2 class="section-title">Чарт Яндекс Музыки</h2>
                <div style="display:flex;gap:8px;">
                    <button class="btn-ghost" onclick="openYmChartView()">Весь чарт</button>
                    <button class="btn-primary ym" style="padding:8px 16px;font-size:12.5px;" onclick="playFromList('ym_chart_home_full', 0, 'ym')">▶ Слушать</button>
                </div>
            </div>
            ${renderTrackListHtml(ld.chart.slice(0, 12), { listKey: 'ym_chart_home' })}
        `;
    }
    box.innerHTML = html;
}

async function fetchLibrary() {
    try {
        const res = await fetch('/api/library');
        const data = await res.json();
        state.library = data;
        state.likedSet = new Set((data.likes || []).map(t => t.id));
        state.dislikedSet = new Set(data.dislikes || []);
        if (Array.isArray(data.offline_ids)) {
            state.offlineSet = new Set(data.offline_ids);
            updateOfflineCountBadges();
        }
        state.likedAlbums = Array.isArray(data.liked_albums) ? data.liked_albums : [];
        state.likedAlbumSet = new Set(state.likedAlbums.map(a => a.id));
        for (const al of state.likedAlbums) {
            if (al && al.id) state.albumCache[al.id] = al;
        }
        if (data.custom_covers && typeof data.custom_covers === 'object') {
            state.customCovers = data.custom_covers;
            try { localStorage.setItem('rift_custom_covers_v1', JSON.stringify(state.customCovers)); } catch (e) {}
        }
        state.playlistTrackMap = {};
        for (const pl of data.playlists || []) {
            state.playlistTrackMap[pl.id] = new Set(pl.track_ids || []);
        }
        renderSidebarPlaylists();
        updateLikeIcons();
        if (getCurrentTrack()) pushPlayerStateToIsland(true);
    } catch (e) {}
}

function syncTrackRowVoteButtons(trackId) {
    if (!trackId) return;
    const isLiked = state.likedSet.has(trackId);
    const isDisliked = state.dislikedSet.has(trackId);
    document.querySelectorAll('.track-row').forEach(row => {
        if (row.dataset.tid !== trackId) return;
        const likeBtn = row.querySelector('.tr-like-btn');
        if (likeBtn) {
            likeBtn.classList.toggle('liked', isLiked);
            const svg = likeBtn.querySelector('svg');
            if (svg) svg.setAttribute('fill', isLiked ? 'currentColor' : 'none');
        }
        const disBtn = row.querySelector('.tr-dislike-btn');
        if (disBtn) {
            disBtn.classList.toggle('disliked', isDisliked);
            const svg = disBtn.querySelector('svg');
            if (svg) svg.setAttribute('fill', isDisliked ? 'currentColor' : 'none');
        }
    });
}

function renderSidebarPlaylists() {
    const box = document.getElementById('sidebar-playlists');
    const likesCount = (state.library.likes || []).length;
    let html = `
        <button class="pl-nav-item ${state.view === 'likes' ? 'active' : ''}" onclick="navigate('likes')">
            <div class="pl-thumb likes">
                <svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
            </div>
            <div class="pl-nav-meta">
                <div class="pl-nav-name">Любимые Rift</div>
                <div class="pl-nav-sub">${likesCount} треков</div>
            </div>
        </button>
    `;
    for (const pl of state.library.playlists || []) {
        const plCov = getCustomCoverUrl('playlist', pl.id) || pl.cover;
        const thumb = plCov
            ? `<img class="pl-thumb" src="${esc(coverImgSrc(plCov, '', 'playlist', pl.id))}" onerror="riftImgErr(this)" alt="">`
            : `<div class="pl-thumb"><svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg></div>`;
        html += `
            <button class="pl-nav-item ${state.view === 'playlist' && state.activePlaylistId === pl.id ? 'active' : ''}" onclick="openPlaylistView(${pl.id})">
                ${thumb}
                <div class="pl-nav-meta">
                    <div class="pl-nav-name">${esc(pl.name)}</div>
                    <div class="pl-nav-sub">Плейлист · ${pl.track_count}</div>
                </div>
            </button>
        `;
    }
    if ((state.likedAlbums || []).length) {
        html += `<div class="sidebar-sub-sep">Избранные альбомы</div>`;
        for (const al of state.likedAlbums.slice(0, 12)) {
            const alCov = coverImgSrc(al.cover, '', 'album', al.id);
            html += `
                <button class="pl-nav-item ${state.view === 'album' && state.activeAlbumId === al.id ? 'active' : ''}" onclick="openAlbumView('${esc(al.id)}')">
                    <img class="pl-thumb" src="${esc(alCov)}" onerror="riftImgErr(this)" alt="">
                    <div class="pl-nav-meta">
                        <div class="pl-nav-name">${esc(al.title)}</div>
                        <div class="pl-nav-sub">Альбом · ${esc(al.artist || 'Исполнитель')}</div>
                    </div>
                </button>
            `;
        }
    }
    box.innerHTML = html;
}

async function toggleLikeTrack(track, btnEl = null) {
    if (!track || !track.id) return;
    try {
        const res = await fetch('/api/likes/toggle', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ track }),
        });
        const data = await res.json();
        if (data.liked) {
            state.likedSet.add(track.id);
            state.dislikedSet.delete(track.id);
            toast(`В Любимых Rift: ${track.title}`);
        } else {
            state.likedSet.delete(track.id);
            toast(`Удалено из Любимых: ${track.title}`);
        }
        if (btnEl) {
            btnEl.classList.toggle('liked', Boolean(data.liked));
            const svg = btnEl.querySelector('svg');
            if (svg) svg.setAttribute('fill', data.liked ? 'currentColor' : 'none');
            if (data.liked) triggerHeartPop(btnEl);
        }
        if (data.liked && getCurrentTrack()?.id === track.id) {
            triggerHeartPop(document.getElementById('btn-np-like'));
            triggerHeartPop(document.getElementById('btn-stage-like'));
        }
        syncTrackRowVoteButtons(track.id);
        updateLikeIcons();
        pushPlayerStateToIsland(true);
        await fetchLibrary();
        if (state.view === 'likes') renderLikesView();
    } catch (e) { toast('Не удалось обновить лайк', true); }
}

function toggleCurrentLike() { const t = getCurrentTrack(); if (t) toggleLikeTrack(t); }

async function toggleDislikeTrack(track, btnEl = null) {
    if (!track || !track.id) return;
    try {
        const res = await fetch('/api/dislikes/toggle', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ track }),
        });
        const data = await res.json();
        if (data.disliked) {
            state.dislikedSet.add(track.id);
            state.likedSet.delete(track.id);
            state.tasteMixDirty = true;
            state.shuffleBag = state.shuffleBag.filter(i => state.queue[i]?.id !== track.id);
            toast(`Дизлайк «${track.title}» — больше не включу`, true);
        } else {
            state.dislikedSet.delete(track.id);
            toast(`Дизлайк снят: ${track.title}`);
        }
        if (btnEl) {
            btnEl.classList.toggle('disliked', data.disliked);
            const svg = btnEl.querySelector('svg');
            if (svg) svg.setAttribute('fill', data.disliked ? 'currentColor' : 'none');
        }
        syncTrackRowVoteButtons(track.id);
        updateLikeIcons();
        pushPlayerStateToIsland(true);
        // Если дизлайкнули текущий играющий трек — мгновенно перелистываем!
        if (data.disliked && getCurrentTrack()?.id === track.id) {
            nextTrack();
        }
    } catch (e) { toast('Не удалось поставить дизлайк', true); }
}

function toggleCurrentDislike() { const t = getCurrentTrack(); if (t) toggleDislikeTrack(t); }

async function recordHistory(track) {
    try {
        await fetch('/api/history', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ track }),
        });
    } catch (e) {}
}

function openCreatePlaylistModal() {
    document.getElementById('pl-name-input').value = '';
    document.getElementById('pl-desc-input').value = '';
    document.getElementById('modal-create-pl').classList.add('open');
    setTimeout(() => document.getElementById('pl-name-input').focus(), 50);
}

async function submitCreatePlaylist() {
    const name = document.getElementById('pl-name-input').value.trim();
    const description = document.getElementById('pl-desc-input').value.trim();
    if (!name) return toast('Введите название плейлиста', true);
    try {
        const res = await fetch('/api/playlists', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name, description }),
        });
        const pl = await res.json();
        if (pl.error) return toast(pl.error, true);
        closeModal('modal-create-pl');
        toast(`Плейлист «${pl.name}» создан`);
        await fetchLibrary();
        if (state.pendingTrackForPlaylist) {
            await addTrackToPlaylist(pl.id, state.pendingTrackForPlaylist);
            state.pendingTrackForPlaylist = null;
        }
        if (state.view === 'library') renderLibraryView();
    } catch (e) { toast('Ошибка создания плейлиста', true); }
}

function renderAddToPlaylistModalList() {
    const track = state.pendingTrackForPlaylist;
    const list = document.getElementById('pl-pick-list');
    const sub = document.getElementById('pl-pick-track-sub');
    if (!list || !track) return;
    if (sub) sub.textContent = `${track.title} — ${track.artist}`;

    const localPls = state.library.playlists || [];
    let html = '';

    html += '<div class="pl-pick-sec">Локальные плейлисты Rift</div>';
    if (!localPls.length) {
        html += '<div style="color:var(--text-sub);font-size:12.5px;padding:4px 2px 8px;">Локальных плейлистов пока нет — введи название ниже и нажми «+ Создать».</div>';
    } else {
        html += localPls.map(p => {
            const hasTrack = Boolean(state.playlistTrackMap[p.id]?.has(track.id));
            return `
                <button class="pl-pick-btn ${hasTrack ? 'in-pl' : ''}" onclick="toggleTrackInLocalPlaylist(${p.id})">
                    <span style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${hasTrack ? '✓ ' : ''}${esc(p.name)}</span>
                    <span style="color:${hasTrack ? 'var(--accent)' : 'var(--text-sub)'};font-size:12px;flex-shrink:0;margin-left:8px;">${hasTrack ? 'В плейлисте' : p.track_count}</span>
                </button>
            `;
        }).join('');
    }

    if (state.ymEnabled) {
        html += '<div class="pl-pick-sec" style="margin-top:10px;color:var(--ym-accent);">Плейлисты Яндекс Музыки</div>';
        if (!state.ymPlaylistsLoaded) {
            html += '<div style="color:var(--text-sub);font-size:12px;padding:4px 2px;">Загружаю плейлисты ЯМ...</div>';
        } else if (!state.ymPlaylists.length) {
            html += '<div style="color:var(--text-sub);font-size:12px;padding:4px 2px;">Плейлистов ЯМ пока нет.</div>';
        } else {
            html += state.ymPlaylists.map(p => `
                <button class="pl-pick-btn ym-pl-btn" onclick="addTrackToYmPlaylist('${esc(p.kind)}', '${esc(p.title)}')">
                    <span style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(p.title)}</span>
                    <span style="color:var(--ym-accent);font-size:11.5px;flex-shrink:0;margin-left:8px;">ЯМ · ${p.track_count}</span>
                </button>
            `).join('');
        }
    }

    list.innerHTML = html;
}

async function openAddToPlaylistModal(track) {
    if (!track || !track.id) {
        toast('Сначала выберите или включите трек', true);
        return;
    }
    state.pendingTrackForPlaylist = { ...track };
    const qInp = document.getElementById('pl-quick-name');
    if (qInp) qInp.value = '';
    renderAddToPlaylistModalList();
    document.getElementById('modal-add-pl').classList.add('open');

    // Актуализируем список локальных плейлистов и (если подключена ЯМ) плейлистов Яндекс Музыки
    await fetchLibrary();
    if (state.ymEnabled && !state.ymPlaylistsLoaded) {
        try {
            const r = await fetch('/api/ym/playlists');
            const d = await r.json();
            if (Array.isArray(d.playlists)) {
                state.ymPlaylists = d.playlists;
                state.ymPlaylistsLoaded = true;
            }
        } catch (e) {}
    }
    if (document.getElementById('modal-add-pl')?.classList.contains('open')) {
        renderAddToPlaylistModalList();
    }
}

async function toggleTrackInLocalPlaylist(playlistId) {
    const track = state.pendingTrackForPlaylist;
    if (!track) return;
    const pl = (state.library.playlists || []).find(p => p.id === playlistId);
    const plName = pl ? pl.name : 'плейлист';
    const alreadyIn = Boolean(state.playlistTrackMap[playlistId]?.has(track.id));
    if (alreadyIn) {
        try {
            const res = await fetch(`/api/playlists/${playlistId}/tracks`, {
                method: 'DELETE',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ track_id: track.id }),
            });
            if (!res.ok) throw new Error('HTTP ' + res.status);
            toast(`Убрано из «${plName}»: ${track.title}`);
            await fetchLibrary();
            renderAddToPlaylistModalList();
            if (state.view === 'playlist' && state.activePlaylistId === playlistId) openPlaylistView(playlistId);
        } catch (e) { toast('Не удалось убрать трек', true); }
        return;
    }
    await addTrackToPlaylist(playlistId, track, false);
}

async function addTrackToPlaylist(playlistId, track, closeAfter = true) {
    if (!track) return;
    const pl = (state.library.playlists || []).find(p => p.id === playlistId);
    const plName = pl ? pl.name : 'плейлист';
    try {
        const res = await fetch(`/api/playlists/${playlistId}/tracks`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ track }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || data.error) throw new Error(data.error || ('HTTP ' + res.status));
        toast(`Добавлено в «${plName}»: ${track.title}`);
        await fetchLibrary();
        if (closeAfter) {
            closeModal('modal-add-pl');
            state.pendingTrackForPlaylist = null;
        } else {
            renderAddToPlaylistModalList();
        }
        if (state.view === 'playlist' && state.activePlaylistId === playlistId) openPlaylistView(playlistId);
    } catch (e) { toast(e.message || 'Не удалось добавить трек', true); }
}

async function addTrackToYmPlaylist(kind, title) {
    const track = state.pendingTrackForPlaylist;
    if (!track) return;
    toast(`Добавляю в ЯМ «${title}»...`);
    try {
        const res = await fetch(`/api/ym/playlist/${encodeURIComponent(kind)}/tracks`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ track }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok || !data.ok) {
            toast(data.error || 'Не удалось добавить в плейлист ЯМ', true);
            return;
        }
        const ymPl = state.ymPlaylists.find(p => String(p.kind) === String(kind));
        if (ymPl) ymPl.track_count = (ymPl.track_count || 0) + 1;
        renderAddToPlaylistModalList();
        toast(`Добавлено в ЯМ «${title}»: ${track.title}`);
    } catch (e) {
        toast('Ошибка сети при добавлении в ЯМ', true);
    }
}

async function quickCreateAndAddTrack() {
    const inp = document.getElementById('pl-quick-name');
    const name = (inp?.value || '').trim();
    if (!name) return toast('Введите название нового плейлиста', true);
    try {
        const res = await fetch('/api/playlists', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name, description: '' }),
        });
        const pl = await res.json();
        if (!res.ok || pl.error) return toast(pl.error || 'Ошибка создания плейлиста', true);
        if (inp) inp.value = '';
        await fetchLibrary();
        if (state.pendingTrackForPlaylist) {
            await addTrackToPlaylist(pl.id, state.pendingTrackForPlaylist, false);
        }
        renderAddToPlaylistModalList();
        if (state.view === 'library') renderLibraryView();
    } catch (e) {
        toast('Не удалось создать плейлист', true);
    }
}

async function deletePlaylist(playlistId) {
    if (!confirm('Удалить этот плейлист?')) return;
    try {
        await fetch(`/api/playlists/${playlistId}`, { method: 'DELETE' });
        toast('Плейлист удалён');
        await fetchLibrary();
        navigate('library');
    } catch (e) {}
}

async function removeTrackFromPlaylist(playlistId, trackId) {
    try {
        await fetch(`/api/playlists/${playlistId}/tracks`, {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ track_id: trackId }),
        });
        toast('Трек удалён из плейлиста');
        await fetchLibrary();
        openPlaylistView(playlistId);
    } catch (e) {}
}

async function exportLibrary() {
    if (window.RiftAndroid && typeof window.RiftAndroid.shareExportedLibrary === 'function') {
        try {
            const res = await fetch('/api/library/export');
            if (res.ok) {
                window.RiftAndroid.shareExportedLibrary(await res.text());
                return;
            }
        } catch (e) {}
    }
    window.location.href = '/api/library/export';
}

async function importLibraryFile(e) {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
        const json = JSON.parse(await file.text());
        const res = await fetch('/api/library/import', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(json),
        });
        const data = await res.json();
        if (data.error) return toast(data.error, true);
        toast(`Импортировано: ${data.imported_likes} лайков, ${data.imported_playlists} плейлистов`);
        await fetchLibrary();
        if (state.view === 'library') renderLibraryView();
    } catch (err) { toast('Неверный JSON-файл', true); }
    finally { e.target.value = ''; }
}

function closeModal(id) { document.getElementById(id).classList.remove('open'); if (id === 'modal-eq') { applyEqToNodes(); if (!state.stageOpen) stopVisualizerLoop(); } }

function setActiveNav(key) {
    ['home', 'search', 'library', 'offline', 'ym-likes', 'ym-chart', 'ym-playlists'].forEach(k => {
        document.getElementById(`nav-${k}`)?.classList.toggle('active', k === key);
        document.getElementById(`mnav-${k}`)?.classList.toggle('active', k === key);
    });
}

function navigate(view) {
    state.view = view;
    setActiveNav(view);
    renderSidebarPlaylists();
    animateViewTransition();
    if (view === 'home') renderHomeView();
    else if (view === 'search') renderSearchView();
    else if (view === 'library') renderLibraryView();
    else if (view === 'offline') renderOfflineView();
    else if (view === 'likes') renderLikesView();
}

function badgeMeta(source) {
    if (source === 'ym') return { cls: 'ym', text: 'ЯМ' };
    if (source === 'sc') return { cls: 'sc', text: 'SC' };
    if (source === 'free') return { cls: 'free', text: 'БЕЗ ВПН' };
    if (source === 'local') return { cls: 'local', text: 'ФАЙЛ' };
    return { cls: 'ytm', text: 'YTM' };
}

function formatCompactCount(num) {
    const n = Number(num || 0);
    if (!n || isNaN(n) || n <= 0) return '';
    if (n >= 1_000_000_000) return (n / 1_000_000_000).toFixed(n >= 10_000_000_000 ? 0 : 1).replace(/\.0$/, '') + 'B';
    if (n >= 1_000_000) return (n / 1_000_000).toFixed(n >= 10_000_000 ? 0 : 1).replace(/\.0$/, '') + 'M';
    if (n >= 1_000) return (n / 1_000).toFixed(n >= 10_000 ? 0 : 1).replace(/\.0$/, '') + 'K';
    return String(Math.round(n));
}

function renderInlineTrackStatsHtml(t) {
    if (!t) return '';
    const cached = state.trackStatsCache[t.id];
    const plays = Number((cached && cached.plays) || t.plays || 0);
    const likes = Number((cached && cached.likes) || t.likes || 0);
    if (!plays && !likes) return '';
    const parts = [];
    if (plays > 0) parts.push(`<span class="st-plays" title="Прослушиваний: ${plays.toLocaleString('ru-RU')}">▶ ${formatCompactCount(plays)}</span>`);
    if (likes > 0) parts.push(`<span class="st-likes" title="Лайков: ${likes.toLocaleString('ru-RU')}">♥ ${formatCompactCount(likes)}</span>`);
    return `<span class="tr-stats-inline tabular">${parts.join('')}</span>`;
}

function renderTrackListHtml(tracks, opts = {}) {
    const listKey = registerTrackList(tracks || [], opts.listKey || null);
    state.viewTrackList = state.trackLists[listKey];
    if (!tracks || !tracks.length) {
        return `<div class="empty-box"><strong>Список пуст</strong>${esc(opts.emptyText || 'Треки появятся здесь.')}</div>`;
    }
    const cur = getCurrentTrack();
    const plArg = opts.playlistId ? String(opts.playlistId) : 'null';
    return `<div class="track-list">${tracks.map((t, i) => {
        const active = cur && cur.id === t.id;
        const liked = state.likedSet.has(t.id);
        const downloaded = isTrackOffline(t.id);
        const bm = badgeMeta(t.source);
        const sizeLabel = (opts.offlineView && t.size_bytes) ? ` · ${fmtBytes(t.size_bytes)}` : '';
        const inlineStats = renderInlineTrackStatsHtml(t);
        return `
            <div class="track-row ${active ? 'active' : ''} src-${bm.cls}" data-tid="${esc(t.id)}" onpointerdown="warmTrackMetaOnPress('${listKey}', ${i})" onclick="playFromList('${listKey}', ${i})" oncontextmenu="event.preventDefault(); openTrackMenu(event, '${listKey}', ${i}, ${plArg})">
                <div class="tr-idx tabular">${i + 1}</div>
                <div class="tr-cover-wrap">
                    <img class="tr-cover" src="${esc(coverImgSrc(t.cover, t.id))}" data-tid="${esc(t.id)}" onerror="riftImgErr(this)" loading="lazy" alt="">
                    <div class="eq-mini"><svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg></div>
                </div>
                <div class="tr-info">
                    <div class="tr-title">${esc(t.title)}${t.explicit ? ' <span class="tr-explicit-tag" title="Оригинал без цензуры (Explicit)">E</span>' : ''}</div>
                    <div class="tr-sub">
                        <span class="src-badge ${bm.cls}">${bm.text}</span>
                        ${downloaded ? '<span class="offline-dot" title="Сохранено в офлайн-папке"></span>' : ''}
                        <span class="tr-artist-link" title="Открыть исполнителя" onclick="event.stopPropagation(); openArtistFromTrack('${esc(t.artist_id || '')}', '${esc(t.artist)}')">${esc(t.artist)}</span>${t.album ? `<span> · ${esc(t.album)}</span>` : ''}${sizeLabel ? `<span>${esc(sizeLabel)}</span>` : ''}${inlineStats}
                    </div>
                </div>
                <button class="tr-act-btn tr-dislike-btn ${state.dislikedSet.has(t.id) ? 'disliked' : ''}" title="Дизлайк" onclick="event.stopPropagation(); toggleDislikeTrack(getTrackFromList('${listKey}', ${i}), this)">
                    <svg width="15" height="15" viewBox="0 0 24 24" fill="${state.dislikedSet.has(t.id) ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="2"><path d="M10 15v4a3 3 0 0 0 3 3l4-9V2H5.72a2 2 0 0 0-2 1.7l-1.38 9a2 2 0 0 0 2 2.3zm7-13h2.67A2.31 2.31 0 0 1 22 4v7a2.31 2.31 0 0 1-2.33 2H17"/></svg>
                </button>
                <button class="tr-act-btn tr-like-btn ${liked ? 'liked' : ''}" title="Лайк" onclick="event.stopPropagation(); toggleLikeTrack(getTrackFromList('${listKey}', ${i}), this)">
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="${liked ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="2"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
                </button>
                <button class="tr-act-btn tr-more-btn" title="Ещё: очередь, скачать, плейлист, статистика" onclick="event.stopPropagation(); openTrackMenu(event, '${listKey}', ${i}, ${plArg})">
                    <svg width="17" height="17" viewBox="0 0 24 24" fill="currentColor"><circle cx="12" cy="5" r="2"/><circle cx="12" cy="12" r="2"/><circle cx="12" cy="19" r="2"/></svg>
                </button>
                <div class="tr-dur tabular ${!t.duration ? 'dur-empty' : ''}">${fmtTrackDur(t.duration)}</div>
            </div>
        `;
    }).join('')}</div>`;
}

function highlightActiveTrackRows() {
    const cur = getCurrentTrack();
    document.querySelectorAll('.track-row').forEach(row => {
        row.classList.toggle('active', Boolean(cur && row.dataset.tid === cur.id));
    });
}

function renderSkeletons(type = 'tracks') {
    if (type === 'cards') return `<div class="cards-grid">${Array(6).fill('<div class="skeleton skel-card"></div>').join('')}</div>`;
    return Array(7).fill('<div class="skeleton skel-row"></div>').join('');
}

async function renderHomeView() {
    const main = document.getElementById('main-content');
    const histSlice = (state.library.history || []).slice(0, 10);
    if (histSlice.length) registerTrackList(histSlice, 'history_home');
    const historyHtml = histSlice.length
        ? `
            <div class="section-head"><h2 class="section-title">Недавно слушали</h2></div>
            <div class="cards-grid">
                ${histSlice.map((t, idx) => `
                    <div class="media-card" onclick="playFromList('history_home', ${idx})">
                        <div class="media-card-img-wrap">
                            <span class="card-src-pill ${badgeMeta(t.source).cls}">${badgeMeta(t.source).text}</span>
                            <img class="media-card-img" src="${esc(coverImgSrc(t.cover, t.id))}" data-tid="${esc(t.id)}" onerror="riftImgErr(this)" loading="lazy" alt="">
                            <button class="card-play-fab" onclick="event.stopPropagation(); playFromList('history_home', ${idx})"><svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg></button>
                        </div>
                        <div class="media-card-title">${esc(t.title)}</div>
                        <div class="media-card-sub"><span class="tr-artist-link" onclick="event.stopPropagation(); openArtistFromTrack('${esc(t.artist_id || '')}', '${esc(t.artist)}')">${esc(t.artist)}</span></div>
                    </div>
                `).join('')}
            </div>
        ` : '';

    const ymQuickHtml = state.ymEnabled ? `
        <div class="section-head"><h2 class="section-title">Яндекс Музыка</h2><span class="section-sub">Подключено · 320 кбит/с</span></div>
        <div class="cards-grid">
            <div class="media-card" onclick="launchYmWave()">
                <div class="media-card-img-wrap" style="background:linear-gradient(135deg,#ffcc00,#ff6a00,#8b5cf6);display:flex;align-items:center;justify-content:center;">
                    <svg width="52" height="52" viewBox="0 0 24 24" fill="none" stroke="#0a0a0d" stroke-width="2.4"><path d="M2 12h3l2-6 4 12 3-8 2 4h6"/></svg>
                </div>
                <div class="media-card-title">Моя волна</div>
                <div class="media-card-sub">Персональный поток ЯМ</div>
            </div>
            <div class="media-card" onclick="openYmLikesView(true)">
                <div class="media-card-img-wrap" style="background:linear-gradient(135deg,#ffcc00,#ff7b00);display:flex;align-items:center;justify-content:center;color:#0a0a0d;">
                    <svg width="52" height="52" viewBox="0 0 24 24" fill="currentColor"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
                </div>
                <div class="media-card-title">Любимые ЯМ</div>
                <div class="media-card-sub">Твоя коллекция</div>
            </div>
            <div class="media-card" onclick="openYmPlaylistsView()">
                <div class="media-card-img-wrap" style="background:linear-gradient(135deg,#1e1e2c,#3b3b58);display:flex;align-items:center;justify-content:center;color:#ffcc00;">
                    <svg width="50" height="50" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M3 7h18M3 12h14M3 17h10"/></svg>
                </div>
                <div class="media-card-title">Плейлисты ЯМ</div>
                <div class="media-card-sub">Подборки аккаунта</div>
            </div>
        </div>
    ` : '';

    const ws = state.waveSettings;
    main.innerHTML = `
        <div class="wave-compact-bar">
            <div class="wave-compact-left">
                <button class="wave-compact-play ${state.ymEnabled ? 'ym-mode' : ''}" onclick="launchSmartWave()">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>
                    Моя волна
                </button>
                <span class="wave-compact-meta">${esc(describeWaveSettings())}</span>
            </div>
            <div class="wave-compact-chips">
                <button class="wave-chip ${ws.diversity === 'discover' ? 'active' : ''}" onclick="quickLaunchWavePreset({diversity:'discover', station:'user:onyourwave', stationLabel:'Моя волна'})">Незнакомое</button>
                <button class="wave-chip ${ws.diversity === 'favorite' ? 'active' : ''}" onclick="quickLaunchWavePreset({diversity:'favorite', station:'user:onyourwave', stationLabel:'Моя волна'})">Любимое</button>
                <button class="wave-chip ${ws.mood_energy === 'active' ? 'active' : ''}" onclick="quickLaunchWavePreset({mood_energy:'active', station:'user:onyourwave', stationLabel:'Моя волна'})">Бодрое</button>
                <button class="wave-chip ${ws.mood_energy === 'calm' ? 'active' : ''}" onclick="quickLaunchWavePreset({mood_energy:'calm', station:'user:onyourwave', stationLabel:'Моя волна'})">Спокойное</button>
                <button class="wave-chip" onclick="loadTasteMixSection(true); launchSmartWave()" title="Собрать свежую пачку треков в Волне">↻ Свежая</button>
                <button class="wave-chip" onclick="openWaveTunerModal()">Настроить</button>
            </div>
        </div>

        <div id="taste-mix-box">
            <div class="section-head"><h2 class="section-title">Под твой вайб</h2></div>
            ${renderSkeletons('cards')}
        </div>
        ${(state.likedAlbums || []).length ? `
            <div class="section-head">
                <h2 class="section-title">Избранные альбомы</h2>
                <span class="section-sub">${state.likedAlbums.length} в локальной базе</span>
            </div>
            ${renderAlbumCardsHtml(state.likedAlbums)}
        ` : ''}
        ${ymQuickHtml}
        ${state.ymEnabled ? `<div id="ym-landing-home">${renderSkeletons('cards')}</div>` : ''}
        ${historyHtml}
        <div id="home-dynamic">${renderSkeletons('tracks')}</div>
    `;
    loadTasteMixSection();
    if (state.ymEnabled) loadYmLandingHome();

    if (!state.homeData) {
        try {
            const res = await fetch('/api/home');
            state.homeData = await res.json();
        } catch (e) { state.homeData = { trending: [], artists: [], albums: [] }; }
    }
    if (state.view !== 'home') return;

    const dyn = document.getElementById('home-dynamic');
    const d = state.homeData;
    let html = '';
    if (d.trending?.length) {
        html += `
            <div class="section-head">
                <h2 class="section-title">Мировые чарты YouTube Music</h2>
                <button class="btn-ghost" onclick="playFromList('ytm_chart_home', 0, 'ytm')">Слушать всё</button>
            </div>
            ${renderTrackListHtml(d.trending, { listKey: 'ytm_chart_home' })}
        `;
    }
    if (d.artists?.length) {
        html += `
            <div class="section-head"><h2 class="section-title">Популярные артисты</h2></div>
            <div class="cards-grid">
                ${d.artists.map(a => `
                    <div class="media-card" onclick="openArtistView('${esc(a.id)}', '${esc(a.name)}')">
                        <div class="media-card-img-wrap round"><img class="media-card-img" src="${esc(coverImgSrc(a.cover, '', 'artist', a.id))}" onerror="riftImgErr(this)" loading="lazy" alt=""></div>
                        <div class="media-card-title">${esc(a.name)}</div>
                        <div class="media-card-sub">${esc(a.subscribers || 'Исполнитель')}</div>
                    </div>
                `).join('')}
            </div>
        `;
    }
    if (d.albums?.length) {
        html += `
            <div class="section-head"><h2 class="section-title">Подборка альбомов</h2></div>
            ${renderAlbumCardsHtml(d.albums)}
        `;
    }
    dyn.innerHTML = html || '<div class="empty-box"><strong>Чарты недоступны</strong>Используйте поиск сверху.</div>';
}


async function loadTasteMixSection(refresh = false) {
    const box = document.getElementById('taste-mix-box');
    if (!box) return;
    const needFetch = refresh || !state.tasteMix || !state.tasteMix.tracks?.length || state.tasteMixDirty;
    if (refresh) {
        box.innerHTML = `<div class="section-head"><h2 class="section-title">Под твой вайб</h2></div>${renderSkeletons('cards')}`;
    }
    if (needFetch) {
        try {
            const tp = new URLSearchParams({
                diversity: state.waveSettings.diversity || 'default',
                mood_energy: state.waveSettings.mood_energy || 'all',
                language: state.waveSettings.language || 'any',
            });
            if (refresh) tp.set('refresh', '1');
            const r = await fetch(`/api/taste/for_you?${tp.toString()}`);
            const fetched = await r.json();
            if (fetched && Array.isArray(fetched.tracks) && fetched.tracks.length) {
                state.tasteMix = fetched;
                state.tasteMixTracks = fetched.tracks.slice();
                state.tasteMixDirty = false;
            } else if (!state.tasteMix) {
                state.tasteMix = fetched || { tracks: [] };
                state.tasteMixTracks = [];
                state.tasteMixDirty = false;
            }
        } catch (e) {
            if (!state.tasteMixTracks.length) {
                box.innerHTML = '';
                return;
            }
        }
    }
    if (state.view !== 'home') return;
    const tm = state.tasteMix;
    const tracks = (tm && tm.tracks && tm.tracks.length) ? tm.tracks : state.tasteMixTracks;
    state.tasteMixTracks = tracks.slice();
    if (tracks.length) registerTrackList(tracks, 'taste_home');
    if (!tracks.length) {
        box.innerHTML = `
            <div class="section-head">
                <div>
                    <h2 class="section-title">Под твой вайб</h2>
                    <div class="section-sub">Послушай 1–2 трека или включи Волну — Rift сразу подстроится под твой вкус</div>
                </div>
                <button class="btn-primary" onclick="launchSmartWave()">▶ Настроить вайб</button>
            </div>
        `;
        return;
    }
    box.innerHTML = `
        <div class="section-head">
            <div>
                <h2 class="section-title">Под твой вайб</h2>
                ${tm?.reason ? `<div style="margin-top:5px;"><span class="vibe-chip">✦ ${esc(tm.reason)}</span></div>` : ''}
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;">
                <button class="btn-ghost" onclick="loadTasteMixSection(true)">Обновить</button>
                <button class="btn-primary" onclick="playTasteMixTrack(0)">▶ Слушать вайб</button>
            </div>
        </div>
        <div class="cards-grid">
            ${tracks.slice(0, 10).map((t, idx) => `
                <div class="media-card" onclick="playTasteMixTrack(${idx})">
                    <div class="media-card-img-wrap">
                        <span class="card-src-pill ${badgeMeta(t.source).cls}">${badgeMeta(t.source).text}</span>
                        <img class="media-card-img" src="${esc(coverImgSrc(t.cover, t.id))}" data-tid="${esc(t.id)}" onerror="riftImgErr(this)" loading="lazy" alt="">
                        <button class="card-play-fab" onclick="event.stopPropagation(); playTasteMixTrack(${idx})"><svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg></button>
                    </div>
                    <div class="media-card-title">${esc(t.title)}</div>
                    <div class="media-card-sub"><span class="tr-artist-link" onclick="event.stopPropagation(); openArtistFromTrack('${esc(t.artist_id || '')}', '${esc(t.artist)}')">${esc(t.artist)}</span></div>
                </div>
            `).join('')}
        </div>
    `;
}

let searchTimer = null;
const searchInput = document.getElementById('search-input');
const searchClear = document.getElementById('search-clear');

searchInput.addEventListener('input', () => {
    const val = searchInput.value.trim();
    searchClear.classList.toggle('show', val.length > 0);
    clearTimeout(searchTimer);
    if (!val) {
        state.searchQuery = '';
        if (state.view === 'search') renderSearchView();
        return;
    }
    searchTimer = setTimeout(() => {
        state.searchQuery = val;
        if (state.view !== 'search') { state.view = 'search'; setActiveNav('search'); }
        runSearch();
    }, 350);
});

searchInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && searchInput.value.trim()) {
        clearTimeout(searchTimer);
        state.searchQuery = searchInput.value.trim();
        state.view = 'search';
        setActiveNav('search');
        runSearch();
    }
});

function clearSearch() {
    searchInput.value = '';
    searchClear.classList.remove('show');
    state.searchQuery = '';
    if (state.view === 'search') renderSearchView();
}

function setSearchTab(tab) {
    state.searchTab = tab;
    if (state.searchQuery) runSearch();
    else renderSearchView();
}

async function runSearch() {
    const q = state.searchQuery;
    const tab = state.searchTab;
    renderSearchShell(true);
    try {
        const res = await fetch(`/api/search?q=${encodeURIComponent(q)}&tab=${encodeURIComponent(tab)}`);
        const data = await res.json();
        if (state.searchQuery !== q || state.searchTab !== tab) return;
        state.searchData = data;
        renderSearchResults();
    } catch (e) {
        if (state.view === 'search') {
            document.getElementById('search-results-box').innerHTML = '<div class="empty-box"><strong>Ошибка сети</strong>Попробуйте ещё раз.</div>';
        }
    }
}

function renderSearchShell(loading = false) {
    const main = document.getElementById('main-content');
    const tabs = [
        ['all', 'Всё', ''],
        ['uncensored', '🔓 Без цензуры', 'uncensored'],
        ['ym', 'Яндекс Музыка', 'ym'],
        ['sc', 'SoundCloud', 'sc'],
        ['tracks', 'YouTube Music', ''],
        ['artists', 'Артисты', ''],
        ['albums', 'Альбомы', ''],
    ];
    main.innerHTML = `
        <div class="filter-pills">
            ${tabs.map(([id, label, cls]) => `
                <button class="filter-pill ${cls} ${state.searchTab === id ? 'active' : ''}" onclick="setSearchTab('${id}')">${label}</button>
            `).join('')}
        </div>
        <div id="search-results-box">${loading ? renderSkeletons(state.searchTab === 'artists' || state.searchTab === 'albums' ? 'cards' : 'tracks') : ''}</div>
    `;
}

function renderSearchView() {
    if (!state.searchQuery) {
        renderSearchShell(false);
        document.getElementById('search-results-box').innerHTML = `
            <div class="empty-box">
                <strong>Поиск: ЯМ, Без цензуры (без VPN), SoundCloud и YouTube Music</strong>
                Введите название трека, строчку из песни (например, «В мой траве 25 тгк» или «Люби меня как Троеточие») или переключитесь на вкладку <b>🔓 Без цензуры</b> — работает в РФ без VPN.
            </div>
        `;
        return;
    }
    renderSearchShell(false);
    renderSearchResults();
}

function renderArtistCardsHtml(list) {
    return `<div class="cards-grid">${list.map(a => {
        const src = a.source || (String(a.id || '').startsWith('ym_') ? 'ym' : (String(a.id || '').startsWith('sc_') ? 'sc' : 'ytm'));
        const bm = badgeMeta(src);
        const fallbackSub = src === 'ym' ? 'Яндекс Музыка' : (src === 'sc' ? 'SoundCloud' : 'YouTube Music');
        return `
            <div class="media-card" onclick="openArtistView('${esc(a.id)}', '${esc(a.name)}')">
                <div class="media-card-img-wrap round">
                    <span class="card-src-pill ${bm.cls}">${bm.text}</span>
                    <img class="media-card-img" src="${esc(coverImgSrc(a.cover, '', 'artist', a.id))}" onerror="riftImgErr(this)" loading="lazy" alt="">
                </div>
                <div class="media-card-title">${esc(a.name)}</div>
                <div class="media-card-sub">${esc(a.subscribers || fallbackSub)}</div>
            </div>
        `;
    }).join('')}</div>`;
}

function renderAlbumCardsHtml(list) {
    return `<div class="cards-grid">${(list || []).map(al => {
        if (al && al.id) state.albumCache[al.id] = { ...al };
        const isYm = al.source === 'ym' || String(al.id || '').startsWith('ym_');
        const liked = state.likedAlbumSet.has(al.id);
        return `
            <div class="media-card" onclick="openAlbumView('${esc(al.id)}')">
                <div class="media-card-img-wrap">
                    <span class="card-src-pill ${isYm ? 'ym' : 'ytm'}">${isYm ? 'ЯМ' : 'YTM'}</span>
                    <button type="button" class="card-like-fab ${liked ? 'liked' : ''}" data-albid="${esc(al.id)}" title="${liked ? 'Убрать альбом из избранного' : 'Добавить альбом в избранное'}" onclick="event.stopPropagation(); toggleLikeAlbumById('${esc(al.id)}', this)">
                        <svg width="15" height="15" viewBox="0 0 24 24" fill="${liked ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="2.2"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
                    </button>
                    <img class="media-card-img" src="${esc(coverImgSrc(al.cover, '', 'album', al.id))}" onerror="riftImgErr(this)" loading="lazy" alt="">
                </div>
                <div class="media-card-title">${esc(al.title)}</div>
                <div class="media-card-sub">${esc(al.artist)}${al.year ? ' · ' + esc(al.year) : ''}</div>
            </div>
        `;
    }).join('')}</div>`;
}

function renderSearchResults() {
    const box = document.getElementById('search-results-box');
    if (!box) return;
    const d = state.searchData;
    const tab = state.searchTab;

    if (tab === 'uncensored') {
        const list = d.free_tracks || [];
        box.innerHTML = list.length
            ? `<div class="section-head" style="margin-top:0;"><div><h2 class="section-title">Версии без цензуры (без VPN)</h2><div class="section-sub">Прямые MP3-зеркала + оригиналы ЯМ/SC · без clean и минусовок</div></div></div>${renderTrackListHtml(list, { listKey: 'search_uncensored' })}`
            : '<div class="empty-box"><strong>Версии без цензуры не найдены</strong>Попробуйте сократить запрос до названия и исполнителя.</div>';
        return;
    }
    if (tab === 'ym') {
        if (d.error) { box.innerHTML = `<div class="empty-box"><strong>Яндекс Музыка</strong>${esc(d.error)}</div>`; return; }
        let html = '';
        if (d.artists?.length) {
            html += `<div class="section-head" style="margin-top:0;"><h2 class="section-title">Артисты Яндекс Музыки</h2></div>${renderArtistCardsHtml(d.artists)}`;
        }
        if (d.ym_tracks?.length) {
            html += `<div class="section-head"><h2 class="section-title">Треки Яндекс Музыки (320k)</h2></div>${renderTrackListHtml(d.ym_tracks)}`;
        }
        if (d.albums?.length) {
            html += `<div class="section-head"><h2 class="section-title">Альбомы Яндекс Музыки</h2></div>${renderAlbumCardsHtml(d.albums)}`;
        }
        box.innerHTML = html || '<div class="empty-box"><strong>В Яндекс Музыке ничего не найдено</strong></div>';
        return;
    }
    if (tab === 'sc') {
        if (d.error) { box.innerHTML = `<div class="empty-box"><strong>SoundCloud</strong>${esc(d.error)}</div>`; return; }
        let html = '';
        if (d.artists?.length) {
            html += `<div class="section-head" style="margin-top:0;"><h2 class="section-title">Артисты SoundCloud</h2></div>${renderArtistCardsHtml(d.artists)}`;
        }
        if (d.sc_tracks?.length) {
            html += `<div class="section-head"><h2 class="section-title">Треки SoundCloud</h2></div>${renderTrackListHtml(d.sc_tracks)}`;
        }
        box.innerHTML = html || '<div class="empty-box"><strong>В SoundCloud ничего не найдено</strong>Попробуйте другое название или вставьте прямую ссылку soundcloud.com/...</div>';
        return;
    }
    if (tab === 'tracks') {
        box.innerHTML = renderTrackListHtml(d.tracks || [], { emptyText: 'Треки YouTube Music не найдены.' });
        return;
    }
    if (tab === 'artists') {
        const list = d.artists || [];
        box.innerHTML = list.length ? renderArtistCardsHtml(list) : '<div class="empty-box"><strong>Артисты не найдены</strong></div>';
        return;
    }
    if (tab === 'albums') {
        const list = d.albums || [];
        box.innerHTML = list.length ? renderAlbumCardsHtml(list) : '<div class="empty-box"><strong>Альбомы не найдены</strong></div>';
        return;
    }

    const combinedTracks = [...(d.ym_tracks || []), ...(d.free_tracks || []), ...(d.sc_tracks || []), ...(d.tracks || [])];
    let html = '';
    if (d.artists?.length) {
        html += `<div class="section-head" style="margin-top:0;"><h2 class="section-title">Артисты</h2></div>${renderArtistCardsHtml(d.artists)}`;
    }
    if (combinedTracks.length) {
        html += `<div class="section-head"><h2 class="section-title">Треки (ЯМ + Без VPN + SC + YTM)</h2><button class="btn-ghost" style="padding:6px 12px;font-size:12px;" onclick="setSearchTab('uncensored')">🔓 Без цензуры</button></div>${renderTrackListHtml(combinedTracks)}`;
    }
    if (d.albums?.length) {
        html += `<div class="section-head"><h2 class="section-title">Альбомы</h2></div>${renderAlbumCardsHtml(d.albums)}`;
    }
    box.innerHTML = html || '<div class="empty-box"><strong>Ничего не найдено</strong>Попробуйте переключить вкладку Яндекс Музыка, SoundCloud или YouTube Music.</div>';
}

function renderArtistPageHtml(data) {
    state.activeArtistId = data.id || null;
    state.activeArtistName = data.name || '';
    const src = data.source || (String(data.id || '').startsWith('ym_') ? 'ym' : (String(data.id || '').startsWith('sc_') ? 'sc' : 'ytm'));
    const isYm = src === 'ym';
    const isSc = src === 'sc';
    const typeLabel = isYm ? 'Яндекс Музыка · 320 кбит/с' : (isSc ? 'SoundCloud · без токена' : 'YouTube Music');
    const secSuffix = isYm ? ' (ЯМ 320k)' : (isSc ? ' (SoundCloud)' : '');
    return `
        <div class="detail-hero">
            <div class="detail-cover round detail-cover-editable" onclick="openCustomCoverModal('artist', '${esc(data.id)}', '${esc(data.name)}', '${esc(data.cover || '')}', true)" title="Нажми, чтобы сменить фото артиста / группы">
                <img class="detail-cover round" style="width:100%;height:100%;box-shadow:none;" src="${esc(coverImgSrc(data.cover, '', 'artist', data.id))}" onerror="riftImgErr(this)" alt="">
                <span class="cover-edit-chip">✎ Фото</span>
            </div>
            <div class="detail-meta">
                <div class="detail-type ${isYm ? 'ym' : (isSc ? 'sc' : '')}">Исполнитель · ${typeLabel}</div>
                <h1 class="detail-title">${esc(data.name)}</h1>
                <div class="detail-sub">${esc(data.subscribers || '')}</div>
                <div class="detail-actions">
                    ${data.tracks?.length ? `<button class="btn-primary ${isYm ? 'ym' : (isSc ? 'sc' : '')}" onclick="playFromCurrentView(0)">▶ Слушать</button>` : ''}
                    <button class="btn-ghost" style="border-color:rgba(255,204,0,0.45);color:var(--ym-accent);" onclick="launchWaveByArtist('${esc(data.name)}', '${esc(isYm ? data.id : '')}')">🌊 Моя волна по артисту</button>
                    <button class="btn-ghost" onclick="openCustomCoverModal('artist', '${esc(data.id)}', '${esc(data.name)}', '${esc(data.cover || '')}', true)">🖼 Сменить фото</button>
                    ${(!isYm && state.ymEnabled) ? `<button class="btn-ghost" onclick="openArtistByName('${esc(data.name)}', 'ym')">⚡ Яндекс Музыка</button>` : ''}
                    ${!isSc ? `<button class="btn-ghost" onclick="openArtistByName('${esc(data.name)}', 'sc')">☁️ SoundCloud</button>` : ''}
                    ${(isYm || isSc) ? `<button class="btn-ghost" onclick="openArtistByName('${esc(data.name)}', 'ytm')">YouTube Music</button>` : ''}
                </div>
            </div>
        </div>
        <div class="section-head"><h2 class="section-title">Популярные треки${secSuffix}</h2></div>
        ${renderTrackListHtml(data.tracks || [])}
        ${data.albums?.length ? `<div class="section-head"><h2 class="section-title">Релизы и альбомы</h2></div>${renderAlbumCardsHtml(data.albums)}` : ''}
        ${data.similar_artists?.length ? `<div class="section-head"><h2 class="section-title">Похожие исполнители</h2></div>${renderArtistCardsHtml(data.similar_artists)}` : ''}
    `;
}

async function openArtistByName(name, prefer = 'ym') {
    state.view = 'artist';
    setActiveNav('');
    const main = document.getElementById('main-content');
    main.innerHTML = renderSkeletons('tracks');
    try {
        const res = await fetch(`/api/artist/resolve?name=${encodeURIComponent(name)}&prefer=${encodeURIComponent(prefer)}`);
        const data = await res.json();
        if (data.error) throw new Error(data.error);
        main.innerHTML = renderArtistPageHtml(data);
    } catch (e) { main.innerHTML = `<div class="empty-box"><strong>Ошибка артиста</strong>${esc(e.message)}</div>`; }
}

async function openArtistView(artistId, artistName = '') {
    state.view = 'artist';
    setActiveNav('');
    const main = document.getElementById('main-content');
    main.innerHTML = renderSkeletons('tracks');
    try {
        const params = new URLSearchParams();
        if (artistName) params.set('name', artistName);
        // Если карточка пришла с YTM (например, из глобального чарта), но подключена ЯМ —
        // сначала проверяем, есть ли этот же артист в Яндекс Музыке (320k)!
        if (!String(artistId).startsWith('ym_') && !String(artistId).startsWith('sc_') && state.ymEnabled && artistName) {
            params.set('prefer_ym', '1');
        }
        const qs = params.toString() ? `?${params.toString()}` : '';
        const res = await fetch(`/api/artist/${encodeURIComponent(artistId)}${qs}`);
        const data = await res.json();
        if (data.error) throw new Error(data.error);
        main.innerHTML = renderArtistPageHtml(data);
    } catch (e) { main.innerHTML = `<div class="empty-box"><strong>Ошибка артиста</strong>${esc(e.message)}</div>`; }
}

async function openAlbumView(albumId) {
    state.view = 'album';
    state.activeAlbumId = albumId;
    setActiveNav('');
    renderSidebarPlaylists();
    const main = document.getElementById('main-content');
    main.innerHTML = renderSkeletons('tracks');
    try {
        const res = await fetch(`/api/album/${encodeURIComponent(albumId)}`);
        const data = await res.json();
        if (data.error) throw new Error(data.error);
        state.albumCache[data.id] = {
            id: data.id,
            source: data.source || (String(data.id || '').startsWith('ym_') ? 'ym' : 'ytm'),
            title: data.title || 'Альбом',
            artist: data.artist || '',
            year: data.year || '',
            cover: data.cover || '',
            track_count: data.track_count || (data.tracks || []).length,
        };
        const isYm = data.source === 'ym' || String(data.id || '').startsWith('ym_');
        const likedAlb = state.likedAlbumSet.has(data.id);
        main.innerHTML = `
            <div class="detail-hero">
                <div class="detail-cover detail-cover-editable" onclick="openCustomCoverModal('album', '${esc(data.id)}', '${esc(data.title)}', '${esc(data.cover || '')}', false)" title="Нажми, чтобы сменить обложку альбома">
                    <img class="detail-cover" style="width:100%;height:100%;box-shadow:none;" src="${esc(coverImgSrc(data.cover, '', 'album', data.id))}" onerror="riftImgErr(this)" alt="">
                    <span class="cover-edit-chip">✎ Обложка</span>
                </div>
                <div class="detail-meta">
                    <div class="detail-type ${isYm ? 'ym' : ''}">Альбом · ${isYm ? 'Яндекс Музыка · 320 кбит/с' : 'YouTube Music'}</div>
                    <h1 class="detail-title">${esc(data.title)}</h1>
                    <div class="detail-sub">
                        <span class="tr-artist-link" onclick="openArtistFromTrack('${esc(data.artist_id || '')}', '${esc(data.artist)}')">${esc(data.artist)}</span>${data.year ? ' · ' + esc(data.year) : ''} · ${data.track_count} треков
                    </div>
                    <div class="detail-actions">
                        <button class="btn-primary ${isYm ? 'ym' : ''}" onclick="playFromCurrentView(0)">▶ Слушать</button>
                        <button class="btn-ghost ${likedAlb ? 'liked-btn' : ''}" id="btn-album-hero-like" onclick="toggleLikeAlbumById('${esc(data.id)}', this)">${likedAlb ? '♥ В избранном' : '♡ В избранное'}</button>
                        <button class="btn-ghost" onclick="downloadCurrentViewOffline('${esc(data.title)}')">⬇ Скачать альбом</button>
                        <button class="btn-ghost" onclick="openCustomCoverModal('album', '${esc(data.id)}', '${esc(data.title)}', '${esc(data.cover || '')}', false)">🖼 Обложка</button>
                    </div>
                </div>
            </div>
            ${renderTrackListHtml(data.tracks || [])}
        `;
    } catch (e) { main.innerHTML = `<div class="empty-box"><strong>Ошибка альбома</strong>${esc(e.message)}</div>`; }
}

function renderLibraryView() {
    const main = document.getElementById('main-content');
    const likes = state.library.likes || [];
    const pls = state.library.playlists || [];
    main.innerHTML = `
        <div class="section-head" style="margin-top:0;">
            <h1 class="section-title" style="font-size:26px;">Медиатека</h1>
            <div style="display:flex;gap:8px;flex-wrap:wrap;">
                <button class="btn-primary" onclick="openCreatePlaylistModal()">+ Плейлист</button>
                <button class="btn-ghost" onclick="openImportUrlModal()">По ссылке</button>
                <button class="btn-ghost" onclick="exportLibrary()">Экспорт</button>
                <button class="btn-ghost" onclick="document.getElementById('import-file').click()">Импорт</button>
            </div>
        </div>
        <div class="cards-grid">
            ${state.ymEnabled ? `
                <div class="media-card" onclick="openYmLikesView(true)">
                    <div class="media-card-img-wrap" style="background:linear-gradient(135deg,#ffcc00,#ff7b00);display:flex;align-items:center;justify-content:center;color:#09090d;">
                        <svg width="52" height="52" viewBox="0 0 24 24" fill="currentColor"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
                    </div>
                    <div class="media-card-title">Любимые ЯМ</div>
                    <div class="media-card-sub">Яндекс Музыка</div>
                </div>
                <div class="media-card" onclick="openYmPlaylistsView()">
                    <div class="media-card-img-wrap" style="background:linear-gradient(135deg,#252538,#121218);display:flex;align-items:center;justify-content:center;color:#ffcc00;">
                        <svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M3 7h18M3 12h14M3 17h10"/></svg>
                    </div>
                    <div class="media-card-title">Плейлисты ЯМ</div>
                    <div class="media-card-sub">Яндекс Музыка</div>
                </div>
            ` : ''}
            <div class="media-card" onclick="navigate('offline')">
                <div class="media-card-img-wrap" style="background:linear-gradient(135deg,#00f5d4,#0ea5e9,#4f46e5);display:flex;align-items:center;justify-content:center;color:#070910;">
                    <svg width="52" height="52" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/><path d="M12 11v6"/><path d="M9.5 14.5L12 17l2.5-2.5"/></svg>
                </div>
                <div class="media-card-title">Офлайн-папка</div>
                <div class="media-card-sub">${state.offlineSet.size} треков без интернета</div>
            </div>
            <div class="media-card" onclick="navigate('likes')">
                <div class="media-card-img-wrap" style="background:linear-gradient(135deg,#4f46e5,#1ed760);display:flex;align-items:center;justify-content:center;">
                    <svg width="52" height="52" viewBox="0 0 24 24" fill="#fff"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
                </div>
                <div class="media-card-title">Любимые Rift</div>
                <div class="media-card-sub">${likes.length} треков</div>
            </div>
            ${pls.map(p => `
                <div class="media-card" onclick="openPlaylistView(${p.id})">
                    <div class="media-card-img-wrap"><img class="media-card-img" src="${esc(coverImgSrc(p.cover, '', 'playlist', p.id))}" onerror="riftImgErr(this)" loading="lazy" alt=""></div>
                    <div class="media-card-title">${esc(p.name)}</div>
                    <div class="media-card-sub">${p.track_count} треков</div>
                </div>
            `).join('')}
        </div>
        ${(state.likedAlbums || []).length ? `<div class="section-head"><h2 class="section-title">Избранные альбомы</h2><span class="section-sub">${state.likedAlbums.length} альбомов</span></div>${renderAlbumCardsHtml(state.likedAlbums)}` : ''}
        ${(state.library.history || []).length ? `<div class="section-head"><h2 class="section-title">История прослушивания</h2></div>${renderTrackListHtml(state.library.history)}` : ''}
    `;
}

function renderLikesView() {
    const main = document.getElementById('main-content');
    const likes = state.library.likes || [];
    main.innerHTML = `
        <div class="detail-hero">
            <div class="detail-cover likes-grad">
                <svg width="68" height="68" viewBox="0 0 24 24" fill="#fff"><path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z"/></svg>
            </div>
            <div class="detail-meta">
                <div class="detail-type">Локальная коллекция</div>
                <h1 class="detail-title">Любимые Rift</h1>
                <div class="detail-sub">${likes.length} треков</div>
                <div class="detail-actions">${likes.length ? `<button class="btn-primary" onclick="playFromCurrentView(0)">▶ Слушать</button><button class="btn-ghost" onclick="downloadCurrentViewOffline('Любимые Rift')">⬇ Скачать всё</button>` : ''}</div>
            </div>
        </div>
        ${renderTrackListHtml(likes, { emptyText: 'Нажмите на сердце рядом с любым треком.' })}
    `;
}

async function openPlaylistView(playlistId) {
    state.view = 'playlist';
    state.activePlaylistId = playlistId;
    setActiveNav('library');
    renderSidebarPlaylists();
    const main = document.getElementById('main-content');
    main.innerHTML = renderSkeletons('tracks');
    try {
        const res = await fetch(`/api/playlists/${playlistId}`);
        const pl = await res.json();
        if (pl.error) throw new Error(pl.error);
        main.innerHTML = `
            <div class="detail-hero">
                <div class="detail-cover detail-cover-editable" onclick="openCustomCoverModal('playlist', '${pl.id}', '${esc(pl.name)}', '${esc(pl.cover || '')}', false)" title="Нажми, чтобы сменить обложку плейлиста">
                    <img class="detail-cover" style="width:100%;height:100%;box-shadow:none;" src="${esc(coverImgSrc(pl.cover, '', 'playlist', pl.id))}" onerror="riftImgErr(this)" alt="">
                    <span class="cover-edit-chip">✎ Обложка</span>
                </div>
                <div class="detail-meta">
                    <div class="detail-type">Плейлист</div>
                    <h1 class="detail-title">${esc(pl.name)}</h1>
                    <div class="detail-sub">${esc(pl.description || '')}${pl.description ? ' · ' : ''}${pl.tracks.length} треков</div>
                    <div class="detail-actions">
                        ${pl.tracks.length ? `<button class="btn-primary" onclick="playFromCurrentView(0)">▶ Слушать</button><button class="btn-ghost" onclick="downloadCurrentViewOffline('${esc(pl.name)}')">⬇ Скачать всё</button>` : ''}
                        <button class="btn-ghost" onclick="openCustomCoverModal('playlist', '${pl.id}', '${esc(pl.name)}', '${esc(pl.cover || '')}', false)">🖼 Обложка</button>
                        <button class="btn-ghost danger" onclick="deletePlaylist(${pl.id})">Удалить</button>
                    </div>
                </div>
            </div>
            ${renderTrackListHtml(pl.tracks, { playlistId: pl.id, emptyText: 'Плейлист пока пуст.' })}
        `;
    } catch (e) { main.innerHTML = `<div class="empty-box"><strong>Ошибка плейлиста</strong>${esc(e.message)}</div>`; }
}

function toggleDrawer(mode) { if (state.drawerMode === mode) closeDrawer(); else openDrawer(mode); }
function openDrawer(mode) {
    state.drawerMode = mode;
    document.getElementById('side-drawer').classList.add('open');
    document.getElementById('dtab-lyrics').classList.toggle('active', mode === 'lyrics');
    document.getElementById('dtab-queue').classList.toggle('active', mode === 'queue');
    document.getElementById('btn-lyrics')?.classList.toggle('active', mode === 'lyrics');
    document.getElementById('btn-queue')?.classList.toggle('active', mode === 'queue');
    updatePlayerToolsBadge();
    if (mode === 'queue') renderQueueDrawer();
    else loadLyricsDrawer(getCurrentTrack());
}
function closeDrawer() {
    state.drawerMode = null;
    document.getElementById('side-drawer').classList.remove('open');
    document.getElementById('btn-lyrics')?.classList.remove('active');
    document.getElementById('btn-queue')?.classList.remove('active');
    updatePlayerToolsBadge();
}

function renderQueueDrawer() {
    const body = document.getElementById('drawer-body');
    if (!state.queue.length) {
        body.innerHTML = '<div class="empty-box"><strong>Очередь пуста</strong>Включите трек или Волну.</div>';
        return;
    }
    const ahead = countRemainingAhead();
    body.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
            <span style="font-size:11.5px;color:var(--text-sub);">Автоподбор: <b>${state.autoplayWave ? 'Вкл' : 'Выкл'}</b> · впереди ${ahead}</span>
            <button class="mini-action-btn" style="flex:0 0 auto;" onclick="state.autoplayWave=!state.autoplayWave; renderQueueDrawer();">Перекл.</button>
        </div>
        ${state.queue.map((t, i) => `
            <div class="queue-item ${i === state.currentIndex ? 'current' : ''}" onclick="playIndex(${i})">
                <img src="${esc(coverImgSrc(t.cover, t.id))}" data-tid="${esc(t.id)}" onerror="riftImgErr(this)" alt="">
                <div class="queue-meta">
                    <div class="queue-title">${esc(t.title)}</div>
                    <div class="queue-artist">${esc(t.artist)}</div>
                </div>
                <button class="tr-act-btn" title="В плейлист" onclick="event.stopPropagation(); openAddToPlaylistModal(state.queue[${i}])" style="width:28px;height:28px;flex-shrink:0;">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
                </button>
            </div>
        `).join('')}
    `;
}

function updateLyricOffsetUi() {
    const el = document.getElementById('lrc-offset-val');
    if (el) el.textContent = `${state.lrcOffset > 0 ? '+' : ''}${state.lrcOffset.toFixed(1)}с`;
}

function loadSavedLyricOffset(trackId) {
    try {
        const map = JSON.parse(localStorage.getItem('rift_lrc_offsets') || '{}');
        state.lrcOffset = Number(map[trackId] || 0);
    } catch (e) { state.lrcOffset = 0; }
    updateLyricOffsetUi();
}

function nudgeLyricOffset(delta) {
    state.lrcOffset = Math.round((state.lrcOffset + delta) * 10) / 10;
    state.lrcOffset = Math.max(-25, Math.min(25, state.lrcOffset));
    updateLyricOffsetUi();
    const t = getCurrentTrack();
    if (t) {
        try {
            const map = JSON.parse(localStorage.getItem('rift_lrc_offsets') || '{}');
            map[t.id] = state.lrcOffset;
            localStorage.setItem('rift_lrc_offsets', JSON.stringify(map));
        } catch (e) {}
    }
    state.lrcActiveIdx = -2;
    syncKaraokeLyrics(audio.currentTime || 0);
}

function resetLyricOffset() {
    state.lrcOffset = 0;
    updateLyricOffsetUi();
    const t = getCurrentTrack();
    if (t) {
        try {
            const map = JSON.parse(localStorage.getItem('rift_lrc_offsets') || '{}');
            delete map[t.id];
            localStorage.setItem('rift_lrc_offsets', JSON.stringify(map));
            const cmap = JSON.parse(localStorage.getItem('rift_lrc_cal_v1') || '{}');
            delete cmap[t.id];
            localStorage.setItem('rift_lrc_cal_v1', JSON.stringify(cmap));
            if (state.lrcBaseLines.length) state.lrcLines = state.lrcBaseLines.map(x => ({ ...x }));
        } catch (e) {}
    }
    state.lrcActiveIdx = -2;
    syncKaraokeLyrics(audio.currentTime || 0);
}

function scrollChildToCenter(container, el) {
    if (!container || !el) return;
    // Используем offsetTop вместо getBoundingClientRect() — 0 forced synchronous reflow!
    const ch = container.clientHeight;
    if (!ch) return;
    const elMid = el.offsetTop + (el.offsetHeight * 0.5);
    const maxScroll = Math.max(0, container.scrollHeight - ch);
    const targetTop = Math.max(0, Math.min(maxScroll, Math.round(elMid - ch * 0.5)));
    if (Math.abs(container.scrollTop - targetTop) < 4) return;
    container.scrollTo({ top: targetTop, behavior: isPerfMode() ? 'auto' : 'smooth' });
}

function _applyStageLineState(el, idx, active) {
    if (!el) return;
    el.classList.toggle('past', idx < active);
    el.classList.toggle('active', idx === active);
    el.classList.toggle('next-up', idx === active + 1);
    el.classList.toggle('future', idx > active + 1);
}

function _applyDrawerLineState(el, idx, active) {
    if (!el) return;
    el.classList.toggle('past', idx < active);
    el.classList.toggle('active', idx === active);
}

function syncKaraokeLyrics(curTime) {
    const lines = state.lrcLines;
    if (!lines.length) return;
    if (state.drawerMode !== 'lyrics' && !state.stageOpen) return;

    const effTime = curTime - 0.12 + (state.lrcOffset || 0);
    // Бинарный поиск активной строки O(log N)
    let lo = 0, hi = lines.length - 1, active = -1;
    while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        if (effTime >= lines[mid].time) {
            active = mid;
            lo = mid + 1;
        } else {
            hi = mid - 1;
        }
    }
    const prev = state.lrcActiveIdx;
    if (active === prev) return;
    state.lrcActiveIdx = active;
    const incremental = prev >= 0 && Math.abs(active - prev) <= 3;

    if (state.drawerMode === 'lyrics') {
        const drawerBody = document.getElementById('drawer-body');
        const nodes = state.lrcDrawerNodes && state.lrcDrawerNodes.length
            ? state.lrcDrawerNodes
            : Array.from(document.querySelectorAll('#lrc-stage .lrc-line'));
        if (nodes.length) {
            if (incremental) {
                const start = Math.max(0, Math.min(prev, active) - 1);
                const end = Math.min(nodes.length - 1, Math.max(prev, active) + 1);
                for (let idx = start; idx <= end; idx++) _applyDrawerLineState(nodes[idx], idx, active);
            } else {
                for (let idx = 0; idx < nodes.length; idx++) _applyDrawerLineState(nodes[idx], idx, active);
            }
            if (active >= 0 && nodes[active]) {
                requestAnimationFrame(() => scrollChildToCenter(drawerBody, nodes[active]));
            }
        }
    }

    if (state.stageOpen) {
        const stageCol = document.getElementById('stage-lyrics-col');
        const snodes = state.lrcStageNodes && state.lrcStageNodes.length
            ? state.lrcStageNodes
            : Array.from(document.querySelectorAll('#stage-lyrics-col .ym-lrc-line'));
        if (snodes.length) {
            if (incremental) {
                const start = Math.max(0, Math.min(prev, active) - 1);
                const end = Math.min(snodes.length - 1, Math.max(prev, active) + 2);
                for (let idx = start; idx <= end; idx++) _applyStageLineState(snodes[idx], idx, active);
            } else {
                for (let idx = 0; idx < snodes.length; idx++) _applyStageLineState(snodes[idx], idx, active);
            }
            if (active >= 0 && snodes[active]) {
                requestAnimationFrame(() => scrollChildToCenter(stageCol, snodes[active]));
            }
        }
    }
}

function applySavedLyricCalibration(trackId, baseLines) {
    if (!trackId || !Array.isArray(baseLines) || !baseLines.length) return baseLines;
    try {
        const map = JSON.parse(localStorage.getItem('rift_lrc_cal_v1') || '{}');
        const cal = map[trackId];
        if (cal && typeof cal.scale === 'number' && typeof cal.shift === 'number') {
            return baseLines.map(ln => ({
                ...ln,
                time: Math.max(0, Math.round((ln.time * cal.scale + cal.shift) * 100) / 100),
            }));
        }
    } catch (e) {}
    return baseLines.map(ln => ({ ...ln }));
}

function saveLyricCalibration(trackId, scale, shift) {
    if (!trackId) return;
    try {
        const map = JSON.parse(localStorage.getItem('rift_lrc_cal_v1') || '{}');
        map[trackId] = { scale, shift };
        const keys = Object.keys(map);
        if (keys.length > 150) delete map[keys[0]];
        localStorage.setItem('rift_lrc_cal_v1', JSON.stringify(map));
    } catch (e) {}
}

function toggleLyricTapSyncMode(forceOff = false) {
    state.lrcTapSyncMode = forceOff ? false : !state.lrcTapSyncMode;
    if (state.lrcTapSyncMode) {
        state.lrcSyncAnchors = [];
        toast('Режим подгонки: кликни по строке, которую поют прямо сейчас (2 клика подгонят и темп!)');
    }
    const btn = document.getElementById('btn-tap-sync');
    if (btn) {
        btn.classList.toggle('sync-on', state.lrcTapSyncMode);
        btn.textContent = state.lrcTapSyncMode ? '🎯 Кликни строку' : '🎯 Подгон';
    }
    document.getElementById('stage-lyrics-col')?.classList.toggle('tap-sync-active', state.lrcTapSyncMode);
}

function handleLyricLineClick(idx) {
    const ln = state.lrcLines[idx];
    if (!ln) return;
    if (state.lrcTapSyncMode && state.lrcBaseLines.length === state.lrcLines.length) {
        const nowT = Number(audio.currentTime || 0);
        const baseT = Number(state.lrcBaseLines[idx].time || 0);
        state.lrcSyncAnchors = state.lrcSyncAnchors.filter(a => a.idx !== idx);
        state.lrcSyncAnchors.push({ idx, baseT, nowT });
        if (state.lrcSyncAnchors.length > 2) state.lrcSyncAnchors.shift();

        let scale = 1.0;
        let shift = nowT - baseT;
        if (state.lrcSyncAnchors.length === 2) {
            const [a1, a2] = state.lrcSyncAnchors;
            const dBase = a2.baseT - a1.baseT;
            const dNow = a2.nowT - a1.nowT;
            if (Math.abs(dBase) >= 2.0 && dBase * dNow > 0) {
                scale = Math.max(0.55, Math.min(1.65, dNow / dBase));
                shift = a2.nowT - a2.baseT * scale;
            }
        }
        state.lrcLines = state.lrcBaseLines.map(item => ({
            ...item,
            time: Math.max(0, Math.round((item.time * scale + shift) * 100) / 100),
        }));
        const curT = getCurrentTrack();
        if (curT) saveLyricCalibration(curT.id, scale, shift);
        state.lrcOffset = 0;
        updateLyricOffsetUi();
        state.lrcActiveIdx = -2;
        syncKaraokeLyrics(nowT);
        if (state.lrcSyncAnchors.length >= 2) {
            toggleLyricTapSyncMode(true);
            toast(`Темп и старт откалиброваны (${scale.toFixed(2)}x) ✓`);
        } else {
            toast('Строка привязана ✓ Кликни ещё 1 строку позже для точной подгонки темпа или нажми 🎯 снова');
        }
        return;
    }
    seekToLyric(ln.time);
}

function seekToLyric(sec) {
    if (!audio.duration || isNaN(audio.duration)) return;
    audio.currentTime = Math.max(0, Math.min(audio.duration, sec));
    if (audio.paused) audio.play().catch(() => {});
    state.lrcActiveIdx = -2;
    syncKaraokeLyrics(audio.currentTime);
}

function renderStageLyricsView(track, data) {
    const col = document.getElementById('stage-lyrics-col');
    if (!col) return;
    col.classList.toggle('reveal-cue', state.lyricRevealMode);
    col.classList.toggle('tap-sync-active', state.lrcTapSyncMode);
    if (!track) {
        col.innerHTML = '<div class="empty-box" style="margin:auto;"><strong>Включите трек</strong>Текст будет появляться точно в момент вокала.</div>';
        return;
    }
    if (track.source === 'radio') {
        col.innerHTML = '<div class="empty-box" style="margin:auto;"><strong>Прямой эфир радио</strong><br>Для живых радиостанций текст недоступен.</div>';
        return;
    }
    if (!data || !data.found) {
        col.innerHTML = `<div class="empty-box" style="margin:auto;"><strong>Текст не найден</strong>Для «${esc(track.title)}» текст не найден автоматически.<div style="margin-top:12px;"><button class="btn-ghost" onclick="promptManualLyricsSearch()">🌐 Найти текст в интернете</button></div></div>`;
        return;
    }
    if (data.instrumental) {
        col.innerHTML = `<div class="empty-box" style="margin:auto;"><strong>Инструментальный трек</strong>В «${esc(track.title)}» нет вокала.</div>`;
        return;
    }
    if (data.synced && Array.isArray(state.lrcLines) && state.lrcLines.length) {
        col.innerHTML = state.lrcLines.map((ln, idx) =>
            `<div class="ym-lrc-line future ${ln.section ? 'is-section' : ''}" data-idx="${idx}" onclick="handleLyricLineClick(${idx})">${esc(ln.text)}</div>`
        ).join('') + `<div class="lyrics-src" style="padding:18px 16px;">${esc(data.source || 'LRCLIB · Sync')}</div>`;
        state.lrcStageNodes = Array.from(col.querySelectorAll('.ym-lrc-line'));
        state.lrcActiveIdx = -2;
        syncKaraokeLyrics(audio.currentTime || 0);
        return;
    }
    col.innerHTML = `
        <div style="white-space:pre-wrap;font-size:21px;line-height:1.7;font-weight:700;color:rgba(245,247,250,0.88);padding:10px 16px;">${esc(data.lyrics)}</div>
        ${data.source ? `<div class="lyrics-src" style="padding:10px 16px;">${esc(data.source)}</div>` : ''}
    `;
}

function promptManualLyricsSearch() {
    const t = getCurrentTrack();
    if (!t) return toast('Сначала включите трек', true);
    const defQ = t.title.includes(' - ') ? t.title : `${t.artist} - ${t.title}`;
    const q = prompt('Введите «Исполнитель - Название» для поиска точного текста:', defQ);
    if (q && q.trim()) {
        loadLyricsDrawer(t, q.trim());
    }
}

let _lyricsDebounceTimer = null;
let _lyricsAbortCtrl = null;

function scheduleLyricsLoad(track, delayMs = 260) {
    clearTimeout(_lyricsDebounceTimer);
    if (_lyricsAbortCtrl) {
        try { _lyricsAbortCtrl.abort(); } catch (e) {}
        _lyricsAbortCtrl = null;
    }
    const tid = track?.id || '';
    _lyricsDebounceTimer = setTimeout(() => {
        if (getCurrentTrack()?.id !== tid) return;
        if (state.drawerMode === 'lyrics' || state.stageOpen) {
            loadLyricsDrawer(track);
        }
    }, delayMs);
}

async function loadLyricsDrawer(track, customQuery = '') {
    clearTimeout(_lyricsDebounceTimer);
    if (_lyricsAbortCtrl) {
        try { _lyricsAbortCtrl.abort(); } catch (e) {}
        _lyricsAbortCtrl = null;
    }
    const body = document.getElementById('drawer-body');
    const stageCol = document.getElementById('stage-lyrics-col');
    state.lrcLines = [];
    state.lrcStageNodes = [];
    state.lrcDrawerNodes = [];
    state.lrcActiveIdx = -1;
    state.lrcTrackId = track ? track.id : null;
    if (!track) {
        if (state.drawerMode === 'lyrics') body.innerHTML = '<div class="empty-box"><strong>Нет активного трека</strong></div>';
        renderStageLyricsView(null, null);
        return;
    }
    if (track.source === 'radio') {
        if (state.drawerMode === 'lyrics') body.innerHTML = '<div class="empty-box"><strong>Прямой эфир радио</strong>Для радиопотоков текст песни не отображается.</div>';
        renderStageLyricsView(track, null);
        return;
    }
    if (state.drawerMode === 'lyrics') body.innerHTML = renderSkeletons('tracks');
    if (state.stageOpen && stageCol) stageCol.innerHTML = renderSkeletons('tracks');
    try {
        const params = new URLSearchParams({
            title: track.title || '',
            artist: track.artist || '',
            album: track.album || '',
            duration: String(Math.round(audio.duration || track.duration || 0)),
            q: `${track.artist} ${track.title}`,
        });
        if (customQuery) params.set('custom_q', customQuery);
        _lyricsAbortCtrl = new AbortController();
        const res = await fetch(`/api/lyrics/${encodeURIComponent(track.id)}?${params.toString()}`, { signal: _lyricsAbortCtrl.signal });
        const data = await res.json();
        if (getCurrentTrack()?.id !== track.id) return;

        state.lrcIsEstimated = Boolean(data.estimated);
        state.lrcLoadedDuration = Math.round(audio.duration || track.duration || 0);
        loadSavedLyricOffset(track.id);
        toggleLyricTapSyncMode(true);
        if (data.synced && Array.isArray(data.lines) && data.lines.length) {
            state.lrcBaseLines = data.lines.map(x => ({ ...x }));
            state.lrcLines = applySavedLyricCalibration(track.id, state.lrcBaseLines);
        } else {
            state.lrcBaseLines = [];
        }
        const pill = document.getElementById('stage-source-pill');
        if (pill && data.source) {
            pill.textContent = `RIFT · ${data.source}`;
        }
        renderStageLyricsView(track, data);

        if (state.drawerMode === 'lyrics') {
            if (!data.found) {
                body.innerHTML = `<div class="empty-box"><strong>Текст не найден</strong>Для «${esc(track.title)}» точный текст не найден.<div style="margin-top:12px;"><button class="btn-ghost" onclick="promptManualLyricsSearch()">🔍 Найти вручную</button></div></div>`;
                return;
            }
            if (data.instrumental) {
                body.innerHTML = `<div class="empty-box"><strong>Инструментальный трек</strong>В «${esc(track.title)}» нет вокала.</div>`;
                return;
            }
            if (data.synced && Array.isArray(data.lines) && data.lines.length) {
                body.innerHTML = `
                    <div style="margin-bottom:10px;">
                        <div class="lrc-badge">♪ ${esc(data.source || 'LRCLIB · Sync')} · клик перематывает</div>
                        <div style="font-size:15px;font-weight:800;">${esc(track.title)}</div>
                        <div style="font-size:12.5px;color:var(--text-sub);">${esc(track.artist)}</div>
                    </div>
                    <div class="lrc-stage" id="lrc-stage">
                        ${state.lrcLines.map((ln, idx) => `<div class="lrc-line ${ln.section ? 'is-section' : ''}" data-idx="${idx}" onclick="handleLyricLineClick(${idx})">${esc(ln.text)}</div>`).join('')}
                    </div>
                `;
                state.lrcDrawerNodes = Array.from(body.querySelectorAll('#lrc-stage .lrc-line'));
                state.lrcActiveIdx = -2;
                syncKaraokeLyrics(audio.currentTime || 0);
                return;
            }
            body.innerHTML = `
                <div style="margin-bottom:14px;">
                    <div style="font-size:15px;font-weight:800;">${esc(track.title)}</div>
                    <div style="font-size:12.5px;color:var(--text-sub);">${esc(track.artist)}</div>
                </div>
                <div class="lyrics-text">${esc(data.lyrics)}</div>
                ${data.source ? `<div class="lyrics-src">${esc(data.source)}</div>` : ''}
            `;
        }
    } catch (e) {
        if (e && e.name === 'AbortError') return;
        if (state.drawerMode === 'lyrics') body.innerHTML = '<div class="empty-box"><strong>Не удалось загрузить текст</strong></div>';
        if (stageCol) stageCol.innerHTML = '<div class="empty-box" style="margin:auto;"><strong>Не удалось загрузить текст</strong></div>';
    }
}

function toggleYmStage() {
    if (state.stageOpen) closeYmStage();
    else openYmStage();
}

let _stageLrcTimer = null;

function startStageLyricSync() {
    if (!isPerfMode()) {
        startSmoothProgressLoop();
        return;
    }
    if (_stageLrcTimer) return;
    _stageLrcTimer = setInterval(() => {
        if (!state.stageOpen) {
            clearInterval(_stageLrcTimer);
            _stageLrcTimer = null;
            return;
        }
        if (!document.hidden && !audio.paused) {
            syncKaraokeLyrics(audio.currentTime || 0);
        }
    }, 180);
}

function stopStageLyricSync() {
    if (_stageLrcTimer) {
        clearInterval(_stageLrcTimer);
        _stageLrcTimer = null;
    }
}

function openYmStage() {
    state.stageOpen = true;
    const stEl = document.getElementById('ym-stage');
    stEl.classList.add('open');
    stEl.scrollTop = 0;
    window.scrollTo(0, 0);
    document.getElementById('btn-stage')?.classList.add('active');
    updatePlayerToolsBadge();
    const cur = getCurrentTrack();
    if (cur) {
        loadCurrentTrackStats(cur);
        if (state.lrcTrackId !== cur.id) loadLyricsDrawer(cur);
        else {
            state.lrcActiveIdx = -2;
            syncKaraokeLyrics(audio.currentTime || 0);
        }
    }
    if (audio.duration && isFinite(audio.duration)) paintWaveform((audio.currentTime || 0) / audio.duration, true);
    startStageLyricSync();
}

function closeYmStage() {
    state.stageOpen = false;
    document.getElementById('ym-stage').classList.remove('open');
    document.getElementById('btn-stage')?.classList.remove('active');
    updatePlayerToolsBadge();
    stopStageLyricSync();
    if (audio.duration && isFinite(audio.duration)) paintWaveform((audio.currentTime || 0) / audio.duration, true);
    applyEqToNodes();
}

function toggleLyricRevealMode() {
    state.lyricRevealMode = !state.lyricRevealMode;
    document.getElementById('stage-lyrics-col')?.classList.toggle('reveal-cue', state.lyricRevealMode);
    const btn = document.getElementById('btn-reveal-mode');
    if (btn) btn.textContent = state.lyricRevealMode ? 'В такт: ВКЛ' : 'Весь текст';
}

// ==============================================================================
// 10-BAND REAL-TIME WEB AUDIO EQUALIZER & LIVE SPECTRUM VISUALIZER
// ==============================================================================

const EQ_FREQS = [32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000];
const EQ_LABELS = ['32', '64', '125', '250', '500', '1K', '2K', '4K', '8K', '16K'];
const EQ_PRESETS = {
    flat:   { name: 'Flat',         gains: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0], preamp: 0 },
    bass:   { name: 'Bass Boost',   gains: [7, 6, 4.5, 2, 0, -0.5, 0, 1, 1.5, 2], preamp: -1.5 },
    phonk:  { name: 'Phonk / Trap', gains: [8, 7, 5, 1.5, -1.5, -1, 1.5, 3, 4, 3.5], preamp: -2 },
    club:   { name: 'Club / EDM',   gains: [5.5, 4.5, 2, 0, -1, 1, 2.5, 4, 5, 4.5], preamp: -1 },
    rock:   { name: 'Rock',         gains: [4.5, 3, 1.5, -1, -1.5, 0.5, 2.5, 4, 4.5, 3.5], preamp: -1 },
    vocal:  { name: 'Vocal',        gains: [-2, -1.5, 0, 2, 4, 4.5, 3.5, 1.5, 0, -1], preamp: 0 },
    pop:    { name: 'Pop',          gains: [-1, 1.5, 3, 3.5, 2, 0, -1, 1.5, 2.5, 2.5], preamp: 0 },
    night:  { name: 'Ночной',       gains: [-3, -2, 0, 1, 1.5, 1, 0, -1.5, -2.5, -3], preamp: 0 },
};

const eqState = {
    enabled: true,
    preset: 'flat',
    preamp: 0,
    gains: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    ctx: null,
    src: null,
    preampNode: null,
    filters: [],
    analyser: null,
    vizRaf: null,
};

try {
    const savedEq = JSON.parse(localStorage.getItem('rift_eq_v6') || 'null');
    if (savedEq && Array.isArray(savedEq.gains) && savedEq.gains.length === 10) {
        eqState.enabled = savedEq.enabled !== false;
        eqState.preset = savedEq.preset || 'custom';
        eqState.preamp = Number(savedEq.preamp || 0);
        eqState.gains = savedEq.gains.map(Number);
    }
} catch (e) {}

function saveEqConfig() {
    try {
        localStorage.setItem('rift_eq_v6', JSON.stringify({
            enabled: eqState.enabled,
            preset: eqState.preset,
            preamp: eqState.preamp,
            gains: eqState.gains,
        }));
    } catch (e) {}
}

function isEqNonFlat() {
    return eqState.enabled && (Math.abs(eqState.preamp) > 0.05 || eqState.gains.some(g => Math.abs(g) > 0.05));
}

function ensureEqAudioGraph(forceCreate = false) {
    try {
        // Не создаём AudioContext и 10 DSP-фильтров впустую, если эквалайзер в нуле (экономит 5-10% ЦП!)
        if (!eqState.ctx && !forceCreate && !isEqNonFlat()) {
            document.getElementById('btn-eq')?.classList.remove('eq-active');
            return;
        }
        const AC = window.AudioContext || window.webkitAudioContext;
        if (!AC) return;
        if (!eqState.ctx) {
            eqState.ctx = new AC();
            eqState.src = eqState.ctx.createMediaElementSource(audio);
            eqState.preampNode = eqState.ctx.createGain();
            eqState.filters = EQ_FREQS.map((freq, idx) => {
                const f = eqState.ctx.createBiquadFilter();
                f.type = idx === 0 ? 'lowshelf' : (idx === EQ_FREQS.length - 1 ? 'highshelf' : 'peaking');
                f.frequency.value = freq;
                f.Q.value = 1.15;
                f.gain.value = 0;
                return f;
            });
            eqState.analyser = eqState.ctx.createAnalyser();
            eqState.analyser.fftSize = 64;
            eqState.analyser.smoothingTimeConstant = 0.8;
            eqState.wiredDsp = false;
            eqState.src.connect(eqState.ctx.destination);
            applyEqToNodes();
        }
        if (eqState.ctx.state === 'suspended') {
            eqState.ctx.resume().catch(() => {});
        }
    } catch (e) {}
}

function rewireEqGraph(needDsp, needAnalyser) {
    if (!eqState.ctx || !eqState.src) return;
    if (eqState.wiredDsp === needDsp && eqState.wiredAnalyser === needAnalyser) return;
    try {
        eqState.src.disconnect();
        eqState.preampNode.disconnect();
        eqState.filters.forEach(f => f.disconnect());
        eqState.analyser.disconnect();
    } catch (e) {}

    let node = eqState.src;
    if (needDsp) {
        node.connect(eqState.preampNode);
        node = eqState.preampNode;
        for (const f of eqState.filters) {
            node.connect(f);
            node = f;
        }
    }
    if (needAnalyser) {
        node.connect(eqState.analyser);
        node = eqState.analyser;
    }
    node.connect(eqState.ctx.destination);
    eqState.wiredDsp = needDsp;
    eqState.wiredAnalyser = needAnalyser;
}

function applyEqToNodes() {
    const active = isEqNonFlat();
    document.getElementById('btn-eq')?.classList.toggle('eq-active', active);
    updatePlayerToolsBadge();
    if (!eqState.ctx || !eqState.preampNode) return;
    const eqOpen = document.getElementById('modal-eq')?.classList.contains('open');
    rewireEqGraph(active, Boolean(eqOpen));
    const linPreamp = active ? Math.pow(10, eqState.preamp / 20) : 1.0;
    eqState.preampNode.gain.setTargetAtTime(linPreamp, eqState.ctx.currentTime, 0.02);
    eqState.filters.forEach((f, idx) => {
        f.gain.setTargetAtTime(active ? eqState.gains[idx] : 0, eqState.ctx.currentTime, 0.02);
    });
}

function buildEqUi() {
    const presetsBox = document.getElementById('eq-presets');
    const grid = document.getElementById('eq-bands-grid');
    if (!presetsBox || !grid) return;

    presetsBox.innerHTML = Object.entries(EQ_PRESETS).map(([key, p]) => `
        <button class="eq-preset-btn ${eqState.preset === key ? 'active' : ''}" onclick="applyEqPreset('${key}')">${esc(p.name)}</button>
    `).join('');

    grid.innerHTML = EQ_LABELS.map((lbl, idx) => `
        <div class="eq-band">
            <div class="eq-db tabular" id="eq-db-${idx}">${eqState.gains[idx] > 0 ? '+' : ''}${eqState.gains[idx]}</div>
            <div class="eq-slider-wrap">
                <input class="eq-slider" id="eq-sl-${idx}" type="range" min="-12" max="12" step="0.5" value="${eqState.gains[idx]}" oninput="setEqBand(${idx}, this.value)">
            </div>
            <div class="eq-freq">${lbl}</div>
        </div>
    `).join('');

    const toggleBtn = document.getElementById('btn-eq-toggle');
    if (toggleBtn) toggleBtn.textContent = eqState.enabled ? 'EQ: ВКЛ' : 'EQ: ВЫКЛ';
    const preSl = document.getElementById('eq-preamp-slider');
    const preVal = document.getElementById('eq-preamp-val');
    if (preSl) preSl.value = eqState.preamp;
    if (preVal) preVal.textContent = `${eqState.preamp > 0 ? '+' : ''}${eqState.preamp} dB`;
}

function openEqModal() {
    ensureEqAudioGraph(true);
    buildEqUi();
    document.getElementById('modal-eq').classList.add('open');
    applyEqToNodes();
    startVisualizerLoop();
}

function toggleEqEnabled() {
    eqState.enabled = !eqState.enabled;
    ensureEqAudioGraph(true);
    applyEqToNodes();
    saveEqConfig();
    buildEqUi();
}

function setEqBand(idx, val) {
    eqState.gains[idx] = parseFloat(val);
    eqState.preset = 'custom';
    const lbl = document.getElementById(`eq-db-${idx}`);
    if (lbl) lbl.textContent = `${eqState.gains[idx] > 0 ? '+' : ''}${eqState.gains[idx]}`;
    document.querySelectorAll('.eq-preset-btn').forEach(b => b.classList.remove('active'));
    ensureEqAudioGraph(true);
    applyEqToNodes();
    saveEqConfig();
}

function setEqPreamp(val) {
    eqState.preamp = parseFloat(val);
    const lbl = document.getElementById('eq-preamp-val');
    if (lbl) lbl.textContent = `${eqState.preamp > 0 ? '+' : ''}${eqState.preamp} dB`;
    ensureEqAudioGraph(true);
    applyEqToNodes();
    saveEqConfig();
}

function applyEqPreset(key) {
    const p = EQ_PRESETS[key];
    if (!p) return;
    eqState.preset = key;
    eqState.gains = [...p.gains];
    eqState.preamp = p.preamp;
    eqState.enabled = true;
    ensureEqAudioGraph(isEqNonFlat());
    applyEqToNodes();
    saveEqConfig();
    buildEqUi();
    toast(`Эквалайзер: ${p.name}`);
}

let _vizTimer = null;
let _vizRaf = null;
let _vizBins = null;
let _vizSmooth = null;

function stopVisualizerLoop() {
    if (_vizTimer) {
        clearInterval(_vizTimer);
        _vizTimer = null;
    }
    if (_vizRaf) {
        cancelAnimationFrame(_vizRaf);
        _vizRaf = null;
    }
    if (eqState.ctx && !isEqNonFlat()) {
        rewireEqGraph(false, false);
    }
}

function startVisualizerLoop() {
    if (_vizTimer || _vizRaf) return;
    const eqCanvas = document.getElementById('eq-viz');
    const eqCtx = eqCanvas ? eqCanvas.getContext('2d') : null;
    if (!eqCtx || !eqCanvas) return;

    const eqGradOled = (() => {
        const g = eqCtx.createLinearGradient(0, 0, 0, eqCanvas.height);
        g.addColorStop(0, '#00f5d4'); g.addColorStop(0.55, '#6366f1'); g.addColorStop(1, '#d946ef');
        return g;
    })();
    const darkMonoFill = 'rgba(220, 224, 234, 0.72)';
    const count = 28;
    if (!_vizSmooth || _vizSmooth.length !== count) {
        _vizSmooth = new Float32Array(count);
    }

    const drawFrame = (smoothBars) => {
        const eqOpen = document.getElementById('modal-eq')?.classList.contains('open');
        if (!eqOpen) {
            stopVisualizerLoop();
            return false;
        }
        if (document.hidden) return true;

        const w = eqCanvas.width, h = eqCanvas.height;
        eqCtx.clearRect(0, 0, w, h);
        eqCtx.fillStyle = currentThemeId === 'dark' ? darkMonoFill : eqGradOled;
        const barW = (w / count) - 3;
        const hasAudio = Boolean(eqState.analyser && eqState.wiredAnalyser && !audio.paused);

        if (hasAudio) {
            if (!_vizBins || _vizBins.length !== eqState.analyser.frequencyBinCount) {
                _vizBins = new Uint8Array(eqState.analyser.frequencyBinCount);
            }
            eqState.analyser.getByteFrequencyData(_vizBins);
        }

        for (let i = 0; i < count; i++) {
            const target = hasAudio ? ((_vizBins[i % _vizBins.length] || 0) / 255) : 0;
            let level = target;
            if (smoothBars) {
                const prev = _vizSmooth[i] || 0;
                level = target > prev ? (prev + (target - prev) * 0.42) : (prev * 0.86);
                _vizSmooth[i] = level;
            }
            const bh = Math.max(3, level * (h - 6));
            const x = i * (barW + 3) + 1;
            const y = h - bh;
            if (smoothBars && eqCtx.roundRect) {
                eqCtx.beginPath();
                eqCtx.roundRect(x, y, barW, bh, [3, 3, 0, 0]);
                eqCtx.fill();
            } else {
                eqCtx.fillRect(x, y, barW, bh);
            }
        }
        return true;
    };

    if (isPerfMode()) {
        _vizTimer = setInterval(() => drawFrame(false), 75);
    } else {
        const rafTick = () => {
            if (!drawFrame(true)) return;
            _vizRaf = requestAnimationFrame(rafTick);
        };
        _vizRaf = requestAnimationFrame(rafTick);
    }
}

// ==============================================================================
// IN-APP SETTINGS MODAL (TOKENS WITHOUT EDITING TXT FILES)
// ==============================================================================

function renderDiscordRpcStatusText(d) {
    const stEl = document.getElementById('set-rpc-st');
    if (!stEl || !d) return;
    if (!d.enabled) {
        stEl.textContent = 'Выключено';
        stEl.style.color = 'var(--text-sub)';
    } else if (d.connected) {
        stEl.textContent = 'Подключено к Discord ✓ (обновляется в реальном времени)';
        stEl.style.color = 'var(--accent)';
    } else if (d.error) {
        stEl.textContent = d.error;
        stEl.style.color = '#fb7185';
    } else {
        stEl.textContent = 'Ожидание подключения к Discord...';
        stEl.style.color = 'var(--ym-accent)';
    }
}

function switchSettingsTab(tab) {
    const tabs = ['sound', 'look', 'sources', 'net'];
    const active = tabs.includes(tab) ? tab : 'sound';
    tabs.forEach(t => {
        document.getElementById(`stab-${t}`)?.classList.toggle('active', t === active);
        const pane = document.getElementById(`spane-${t}`);
        if (pane) pane.style.display = t === active ? '' : 'none';
    });
    if (active === 'net') loadNetworkDiagnostics();
}

function getAudioQualityLabel(q) {
    const val = String(q || state.audioQuality || 'auto').toLowerCase();
    if (val === '128') return '128 кбит/с';
    if (val === '192') return '192 кбит/с';
    if (val === '320') return '320 кбит/с';
    return 'Авто';
}

function syncAudioQualityUi() {
    const q = state.audioQuality || 'auto';
    ['auto', '128', '192', '320'].forEach(opt => {
        document.getElementById(`qopt-${opt}`)?.classList.toggle('active', opt === q);
    });
    const badge = document.getElementById('set-quality-badge');
    if (badge) badge.textContent = getAudioQualityLabel(q);
}

function applyAudioQuality(quality, saveToServer = true, showNotice = true) {
    const q = ['auto', '128', '192', '320'].includes(String(quality)) ? String(quality) : 'auto';
    const changed = state.audioQuality !== q;
    state.audioQuality = q;
    try { localStorage.setItem('rift_audio_quality_v1', q); } catch (e) {}
    syncAudioQualityUi();
    if (saveToServer) {
        fetch('/api/settings/ui', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ audio_quality: q }),
        }).catch(() => {});
    }
    if (changed && showNotice) {
        const cur = getCurrentTrack();
        toast(`Качество звука: ${getAudioQualityLabel(q)}`);
        // Если прямо сейчас играет сетевой трек — бесшовно переподключаем на той же секунде в новом битрейте
        if (cur && cur.source !== 'local' && cur.source !== 'radio' && !isTrackOffline(cur.id) && audio.src && !audio.paused) {
            const pos = Number(audio.currentTime || state.lastKnownPos || 0);
            reconnectCurrentTrackAtPos(pos, false);
        }
    }
}

function cycleAudioQuality() {
    const order = ['auto', '128', '192', '320'];
    const idx = order.indexOf(state.audioQuality || 'auto');
    const next = order[(idx + 1) % order.length];
    applyAudioQuality(next, true, true);
}

async function loadNetworkDiagnostics() {
    const sumEl = document.getElementById('net-diag-summary');
    const listEl = document.getElementById('net-diag-list');
    if (!listEl) return;
    let srvEvents = [];
    let srvStats = { resumes: 0, errors: 0, hls_retries: 0 };
    try {
        const res = await fetch('/api/diagnostics/network');
        if (res.ok) {
            const d = await res.json();
            srvEvents = Array.isArray(d.events) ? d.events : [];
            srvStats = d.stats || srvStats;
        }
    } catch (e) {}

    const allEvents = [...state.netDiagLog, ...srvEvents].slice(0, 18);
    if (sumEl) {
        sumEl.textContent = `Качество: ${getAudioQualityLabel(state.audioQuality)} · Авто-восстановлений: ${srvStats.resumes || 0} · Ошибок: ${srvStats.errors || 0}`;
    }
    if (!allEvents.length) {
        listEl.innerHTML = '<div class="net-diag-empty">Сбоев сети за сессию не зафиксировано — поток стабилен.</div>';
        return;
    }
    listEl.innerHTML = allEvents.map(ev => {
        const cls = ev.recovered ? 'net-diag-row ok' : 'net-diag-row';
        const src = esc((ev.source || 'net').toUpperCase());
        return `<div class="${cls}"><b>[${esc(ev.time_str || '')} · ${src}]</b> ${esc(ev.reason || ev.stage || '')}</div>`;
    }).join('');
}

async function clearNetworkDiagnostics() {
    state.netDiagLog = [];
    try { await fetch('/api/diagnostics/network', { method: 'DELETE' }); } catch (e) {}
    loadNetworkDiagnostics();
    toast('Журнал диагностики очищен');
}

async function openSettingsModal(initialTab = 'sound') {
    const el = document.getElementById('set-ym-input');
    if (el) el.value = '';
    syncPresetCardsUi();
    syncAudioQualityUi();
    switchSettingsTab(initialTab);
    document.getElementById('modal-settings').classList.add('open');
    try {
        const [rTok, rRpc] = await Promise.all([
            fetch('/api/settings/tokens'),
            fetch('/api/settings/discord'),
        ]);
        const st = await rTok.json();
        document.getElementById('set-ym-st').textContent = st.ym_set ? '· подключён ✓' : '· не задан';
        const rpc = await rRpc.json();
        const chk = document.getElementById('set-rpc-enabled');
        const cid = document.getElementById('set-rpc-cid');
        const dm = document.getElementById('set-rpc-mode');
        if (chk) chk.checked = Boolean(rpc.enabled);
        if (cid) cid.value = rpc.client_id || '';
        if (dm) dm.value = rpc.display_mode || 'app';
        renderDiscordRpcStatusText(rpc);
    } catch (e) {}
}

async function saveSettingsTokens() {
    const ymVal = (document.getElementById('set-ym-input')?.value || '').trim();
    const rpcEnabled = Boolean(document.getElementById('set-rpc-enabled')?.checked);
    const rpcCid = (document.getElementById('set-rpc-cid')?.value || '').trim();
    const rpcMode = document.getElementById('set-rpc-mode')?.value || 'app';

    if (rpcEnabled && !rpcCid.replace(/\D+/g, '')) {
        toast('Для Discord RPC вставьте Application ID (только цифры)', true);
        return;
    }

    try {
        const rpcRes = await fetch('/api/settings/discord', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ enabled: rpcEnabled, client_id: rpcCid, display_mode: rpcMode }),
        });
        const rpcData = await rpcRes.json();
        renderDiscordRpcStatusText(rpcData);

        if (ymVal) {
            const res = await fetch('/api/settings/tokens', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ ym_token: ymVal }),
            });
            const data = await res.json();
            if (data.ok) {
                state.ymLanding = null;
                state.tasteMixDirty = true;
                await checkYmStatus();
                if (state.view === 'home') renderHomeView();
            }
        }

        await saveCustomTheme(true);
        closeModal('modal-settings');
        if (rpcEnabled) {
            toast(rpcData.connected ? 'Discord RPC подключён ✓' : (rpcData.error || 'Discord RPC сохранён — подключится при запуске Discord'));
        } else {
            toast(ymVal ? 'Настройки и токен ЯМ сохранены ✓' : 'Настройки сохранены ✓');
        }
    } catch (e) {
        toast('Не удалось сохранить настройки', true);
    }
}

function openFullscreenPlayer() { document.getElementById('fs-player').classList.add('open'); }
function closeFullscreenPlayer() { document.getElementById('fs-player').classList.remove('open'); }

(() => {
    const zone = document.getElementById('fs-swipe-zone');
    let sx = 0, sy = 0;
    zone.addEventListener('touchstart', (e) => { sx = e.touches[0].clientX; sy = e.touches[0].clientY; }, { passive: true });
    zone.addEventListener('touchend', (e) => {
        const dx = e.changedTouches[0].clientX - sx;
        const dy = e.changedTouches[0].clientY - sy;
        if (Math.abs(dy) > 75 && dy > Math.abs(dx)) closeFullscreenPlayer();
        else if (Math.abs(dx) > 65 && Math.abs(dx) > Math.abs(dy)) { if (dx < 0) nextTrack(); else prevTrack(); }
    }, { passive: true });
})();


// ==============================================================================
// THEME SYSTEM — ПРЯМОЙ ТУМБЛЕР (OLED / ТЁМНАЯ МИНИМАЛИЗМ)
// ==============================================================================

const RIFT_THEMES = [
    { id: 'oled', label: 'OLED',   cls: 'theme-oled' },
    { id: 'dark', label: 'Тёмная', cls: 'theme-dark' },
];
let currentThemeId = localStorage.getItem('rift_theme_v6') === 'dark' ? 'dark' : 'oled';

function applyTheme(themeId, notifyDesktop = true) {
    const found = themeId === 'dark' ? RIFT_THEMES[1] : RIFT_THEMES[0];
    currentThemeId = found.id;
    document.body.classList.remove('theme-oled', 'theme-dark', 'theme-midnight', 'theme-light');
    document.body.classList.add(found.cls);
    document.getElementById('theme-opt-oled')?.classList.toggle('active', found.id === 'oled');
    document.getElementById('theme-opt-dark')?.classList.toggle('active', found.id === 'dark');
    try { localStorage.setItem('rift_theme_v6', found.id); } catch (e) {}
    if (notifyDesktop) {
        fetch('/api/desktop/theme', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ theme: found.id }),
        }).catch(() => {});
    }
}

// ==============================================================================
// PERFORMANCE / QUALITY PRESET ENGINE (v8.1.4)
// ==============================================================================

function syncPresetCardsUi() {
    const isPerf = isPerfMode();
    document.getElementById('preset-card-performance')?.classList.toggle('active', isPerf);
    document.getElementById('preset-card-quality')?.classList.toggle('active', !isPerf);
    const badge = document.getElementById('set-preset-badge');
    if (badge) {
        badge.textContent = isPerf ? '⚡ Производительность' : '✨ Качество';
    }
}

function applyPerformancePreset(presetId, notifyUser = false, syncBackend = true) {
    currentPerfPreset = presetId === 'performance' ? 'performance' : 'quality';
    const isPerf = isPerfMode();
    document.body.classList.toggle('preset-performance', isPerf);
    document.body.classList.toggle('preset-quality', !isPerf);
    try { localStorage.setItem('rift_perf_preset_v1', currentPerfPreset); } catch (e) {}
    syncPresetCardsUi();
    if (syncBackend) {
        fetch('/api/settings/ui', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ preset: currentPerfPreset }),
        }).catch(() => {});
    }

    // Переключаем циклы визуализации и 60 FPS скраббера на лету без перезагрузки!
    if (isPerf) {
        stopSmoothProgressLoop();
        state.dynamicRgb = '0, 245, 212';
        document.documentElement.style.setProperty('--dynamic-rgb', state.dynamicRgb);
        if (state.stageOpen) startStageLyricSync();
    } else {
        stopStageLyricSync();
        if (!audio.paused) startSmoothProgressLoop();
        const cur = getCurrentTrack();
        if (cur?.cover) extractDominantColor(cur.cover);
    }

    if (document.getElementById('modal-eq')?.classList.contains('open')) {
        stopVisualizerLoop();
        startVisualizerLoop();
    }

    pushPlayerStateToIsland(true);
    if (notifyUser) {
        toast(isPerf
            ? 'Пресет: ⚡ Производительность (минимум нагрузки и батареи)'
            : 'Пресет: ✨ Качество (60 FPS анимации, стекло и адаптивный цвет)');
    }
}

audio.addEventListener('play', () => ensureEqAudioGraph());

// ==============================================================================
// DESKTOP FRAMELESS WINDOW CONTROLS (ZERO WHITE TITLEBAR)
// ==============================================================================

const isFramelessDesktop = new URLSearchParams(window.location.search).get('desktop') === '1';
if (isFramelessDesktop) {
    document.body.classList.add('is-desktop');
}
window.addEventListener('pywebviewready', () => {
    document.body.classList.add('is-desktop');
});

function desktopWinAction(action) {
    if (window.pywebview && window.pywebview.api && typeof window.pywebview.api[action] === 'function') {
        try {
            window.pywebview.api[action]();
            return;
        } catch (e) {}
    }
    fetch(`/api/desktop/window/${encodeURIComponent(action)}`, { method: 'POST' }).catch(() => {});
}


// ==============================================================================
// PC DYNAMIC ISLAND SYNC BRIDGE (EVENT-DRIVEN LONG-POLLING -> ~0% IDLE CPU)
// ==============================================================================

let _lastIslandPush = 0;

function pushPlayerStateToIsland(force = false) {
    const now = Date.now();
    // В обычном воспроизведении отправляем не чаще раза в 5 сек (островок сам тикает локально!)
    if (!force && now - _lastIslandPush < 5000) return;
    _lastIslandPush = now;
    const t = getCurrentTrack();
    const payload = {
        id: t ? t.id : '',
        title: t ? t.title : 'Ничего не играет',
        artist: t ? t.artist : 'Включи трек или волну',
        album: t ? (t.album || '') : '',
        cover: t ? (getCustomCoverUrl('track', t.id) || t.cover || '') : '',
        source: t ? t.source : 'ytm',
        playing: !audio.paused && Boolean(audio.src),
        current_time: Number(audio.currentTime || 0),
        duration: Number(audio.duration || t?.duration || 0),
        liked: Boolean(t && state.likedSet.has(t.id)),
        disliked: Boolean(t && state.dislikedSet.has(t.id)),
        rgb: state.dynamicRgb || '0, 245, 212',
        volume: Number(audio.volume ?? 0.9),
        muted: Boolean(audio.muted),
        theme: currentThemeId || 'oled',
        preset: currentPerfPreset || 'quality',
    };
    try {
        if (window.RiftAndroid && typeof window.RiftAndroid.updateNowPlaying === 'function') {
            window.RiftAndroid.updateNowPlaying(JSON.stringify(payload));
        }
    } catch (e) {}
    fetch('/api/player/state', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
    }).catch(() => {});
}

window.riftHandleNativeCommand = function (cmd, value = null) {
    const c = String(cmd || '').trim().toLowerCase();
    if (c === 'toggle') {
        togglePlay();
    } else if (c === 'next') {
        nextTrack();
    } else if (c === 'prev') {
        prevTrack();
    } else if (c === 'play') {
        resumeOrReconnectPlayback();
    } else if (c === 'pause') {
        state.userPaused = true;
        const _curT = getCurrentTrack();
        if (_curT && audio.currentTime > 0) {
            state.lastKnownTrackId = _curT.id;
            state.lastKnownPos = audio.currentTime;
        }
        if (audio && !audio.paused) audio.pause();
    } else if (c === 'like') {
        toggleCurrentLike();
    } else if (c === 'dislike') {
        toggleCurrentDislike();
    } else if (c === 'mute') {
        toggleMute();
    } else if (c === 'volume' && value != null) {
        const v = Math.max(0, Math.min(1, Number(value)));
        audio.muted = v === 0;
        audio.volume = v;
        if (v > 0) state.lastVolume = v;
        volSlider.value = v;
        syncVolumeIcon();
        pushPlayerStateToIsland(true);
    } else if (c === 'seek' && value != null && audio.duration && isFinite(audio.duration)) {
        const sec = Math.max(0, Math.min(audio.duration, Number(value)));
        audio.currentTime = sec;
        paintWaveform(sec / audio.duration);
        updateTimeLabels(sec, audio.duration);
        pushPlayerStateToIsland(true);
    }
};

async function runIslandCommandLoop() {
    // Event-driven long-polling: спит на сервере до 12 сек без единого лишнего запроса, но срабатывает мгновенно!
    while (true) {
        try {
            const res = await fetch('/api/player/commands?wait=12');
            if (!res.ok) { await new Promise(r => setTimeout(r, 2000)); continue; }
            const data = await res.json();
            for (const item of data.commands || []) {
                if (item.cmd === 'chatgpt') {
                    await handleChatGPTRequest(item.value);
                } else {
                    window.riftHandleNativeCommand(item.cmd, item.value != null ? item.value : null);
                }
            }
        } catch (e) {
            await new Promise(r => setTimeout(r, 2000));
        }
    }
}

// The ChatGPT companion only receives track metadata and player results.
function chatGPTTrack(track) {
    if (!track) return null;
    return { id: String(track.id || ''), title: track.title || '', artist: track.artist || '', album: track.album || '', duration: Number(track.duration || 0) };
}

async function handleChatGPTRequest(request) {
    if (!request || Date.now() / 1000 >= request.deadline) return;
    const value = request.value || {};
    const current = () => ({ track: chatGPTTrack(getCurrentTrack()), playing: !audio.paused && Boolean(audio.src), position: Number(audio.currentTime || 0), duration: Number.isFinite(audio.duration) ? audio.duration : 0, volume: Math.round(audio.volume * 100), muted: audio.muted, queue_length: state.queue.length, current_index: state.currentIndex });
    const checkDeadline = () => { if (Date.now() / 1000 >= request.deadline) throw new Error('Request expired before completion'); };
    async function localApi(path, body) {
        checkDeadline();
        const options = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
        const response = await fetch(path, options);
        const data = await response.json();
        if (!response.ok || data.error) throw new Error('Rift could not complete the library request');
        return data;
    }
    const playlistId = () => {
        if (!Number.isSafeInteger(value.playlist_id) || value.playlist_id < 1) throw new Error('Invalid playlist identifier');
        return value.playlist_id;
    };
    const page = (items) => {
        const offset = Number.isSafeInteger(value.offset) && value.offset >= 0 ? value.offset : 0;
        const limit = Number.isSafeInteger(value.limit) ? Math.min(50, Math.max(1, value.limit)) : 20;
        return { total: items.length, offset, items: items.slice(offset, offset + limit) };
    };
    let result;
    try {
        switch (request.action) {
            case 'status': result = current(); break;
            case 'queue': result = { ...page(state.queue.map(chatGPTTrack)), current_index: state.currentIndex }; break;
            case 'list_playlists': {
                const library = await localApi('/api/library');
                result = page((library.playlists || []).map(p => ({ id: p.id, name: p.name, description: p.description, track_count: p.track_count })));
                break;
            }
            case 'get_playlist': {
                const playlist = await localApi(`/api/playlists/${playlistId()}`);
                result = { id: playlist.id, name: playlist.name, description: playlist.description, ...page((playlist.tracks || []).map(chatGPTTrack)) };
                break;
            }
            case 'create_playlist': {
                const name = typeof value.name === 'string' ? value.name.trim() : '';
                const description = typeof value.description === 'string' ? value.description.trim() : '';
                if (!name || name.length > 80 || description.length > 240) throw new Error('Invalid playlist name or description');
                const playlist = await localApi('/api/playlists', { name, description });
                result = { id: playlist.id, name: playlist.name, description: playlist.description, track_count: playlist.track_count };
                fetchLibrary();
                break;
            }
            case 'add_current_to_playlist': {
                const track = getCurrentTrack();
                if (!track) throw new Error('No current track');
                await localApi(`/api/playlists/${playlistId()}/tracks`, { track });
                result = { playlist_id: value.playlist_id, track: chatGPTTrack(track), saved: true };
                fetchLibrary();
                break;
            }
            case 'play_playlist':
            case 'queue_playlist': {
                const pl = await localApi(`/api/playlists/${playlistId()}`);
                checkDeadline();
                if (!Array.isArray(pl.tracks) || !pl.tracks.length) throw new Error('Playlist is empty');
                if (request.action === 'play_playlist') {
                    playQueue(pl.tracks, 0);
                } else {
                    state.queue = state.queue.concat(pl.tracks.map(t => ({ ...t })));
                    if (state.shuffle) rebuildShuffleBag();
                    if (state.drawerMode === 'queue') renderQueueDrawer();
                }
                result = { accepted: true, playlist_id: pl.id, name: pl.name, track_count: pl.tracks.length, ...current() };
                break;
            }
            case 'play_queue_item': {
                const track = state.queue[value.index];
                if (!Number.isSafeInteger(value.index) || value.index < 0 || !track || String(track.id) !== value.track_id) throw new Error('Queue changed; read it again');
                playIndex(value.index);
                result = { accepted: true, ...current() };
                break;
            }
            case 'play':
                if (!audio.src) {
                    if (!state.queue.length) throw new Error('The playback queue is empty');
                    playIndex(Math.max(0, state.currentIndex));
                } else if (audio.paused) window.riftHandleNativeCommand('play');
                result = { accepted: true, ...current() }; break;
            case 'pause':
                window.riftHandleNativeCommand('pause');
                result = { accepted: true, ...current() }; break;
            case 'next':
            case 'prev':
                if (!state.queue.length) throw new Error('The playback queue is empty');
                window.riftHandleNativeCommand(request.action);
                result = { accepted: true, ...current() }; break;
            case 'volume':
                if (!Number.isInteger(value.percent) || value.percent < 0 || value.percent > 100) throw new Error('Volume must be 0–100');
                window.riftHandleNativeCommand('volume', value.percent / 100);
                result = { accepted: true, ...current() }; break;
            case 'seek':
                if (!Number.isFinite(value.seconds) || value.seconds < 0 || !Number.isFinite(audio.duration) || value.seconds > audio.duration) throw new Error('Seek position is unavailable');
                window.riftHandleNativeCommand('seek', value.seconds);
                result = { accepted: true, ...current() }; break;
            default: throw new Error('Unsupported request');
        }
    } catch (error) {
        result = { error: error.message || 'Player action failed' };
    }
    await fetch('/api/chatgpt/result', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: request.id, result }) }).catch(() => {});
}

async function toggleDesktopIsland() {
    try {
        const res = await fetch('/api/desktop/island/toggle', { method: 'POST' });
        const data = await res.json();
        if (!data.ok) {
            toast(data.error || 'Островок работает в ПК-приложении Rift', true);
            return;
        }
        const btn = document.getElementById('btn-island-toggle');
        if (btn) btn.classList.toggle('island-on', Boolean(data.visible));
        toast(data.visible ? 'Островок включён наверху экрана' : 'Островок скрыт');
    } catch (e) {
        toast('Островок доступен при запуске через Rift_Desktop.bat / Rift.exe', true);
    }
}

window.riftOnAppResume = function () {
    const t = getCurrentTrack();
    try {
        if (!state.userPaused && eqState.ctx && eqState.ctx.state === 'suspended') {
            eqState.ctx.resume().catch(() => {});
        }
    } catch (e) {}
    // Если экран включили и WebView самовольно уронил играющий поток (не пользовательская пауза) — восстанавливаем!
    if (t && audio.src && !state.userPaused && audio.paused && !audio.ended) {
        resumeOrReconnectPlayback();
    }
    pushPlayerStateToIsland(true);
};

document.addEventListener('visibilitychange', () => {
    document.body.classList.toggle('tab-hidden', document.hidden);
    if (document.hidden) {
        stopSmoothProgressLoop();
    } else {
        if (!audio.paused && !isPerfMode()) startSmoothProgressLoop();
        window.riftOnAppResume();
    }
});

audio.addEventListener('play', () => pushPlayerStateToIsland(true));
audio.addEventListener('playing', () => pushPlayerStateToIsland(true));
audio.addEventListener('pause', () => pushPlayerStateToIsland(true));
audio.addEventListener('seeked', () => pushPlayerStateToIsland(true));
audio.addEventListener('loadedmetadata', () => {
    const cur = getCurrentTrack();
    if (cur && cur.source !== 'radio' && audio.duration && isFinite(audio.duration) && audio.duration > 1) {
        const realDur = Math.round(audio.duration);
        if (!cur.duration || cur.duration <= 0) {
            cur.duration = realDur;
            Object.values(state.trackLists || {}).forEach(list => {
                if (!Array.isArray(list)) return;
                list.forEach(item => {
                    if (item && item.id === cur.id && (!item.duration || item.duration <= 0)) {
                        item.duration = realDur;
                    }
                });
            });
            document.querySelectorAll('.track-row').forEach(row => {
                if (row.dataset.tid !== cur.id) return;
                const durEl = row.querySelector('.tr-dur');
                if (durEl) {
                    durEl.textContent = fmtTime(realDur);
                    durEl.classList.remove('dur-empty');
                }
            });
            if (cur.source !== 'local') {
                fetch('/api/track/duration', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ track_id: cur.id, duration: realDur }),
                }).catch(() => {});
            }
        }
    }
    pushPlayerStateToIsland(true);
    if (cur && state.lrcIsEstimated && state.lrcBaseLines.length && audio.duration && isFinite(audio.duration) && state.lrcLoadedDuration > 10 && Math.abs(audio.duration - state.lrcLoadedDuration) > 4) {
        const ratio = audio.duration / state.lrcLoadedDuration;
        if (ratio > 0.45 && ratio < 2.2) {
            state.lrcBaseLines = state.lrcBaseLines.map(ln => ({
                ...ln,
                time: Math.max(0, Math.round(ln.time * ratio * 100) / 100),
            }));
            state.lrcLines = applySavedLyricCalibration(cur.id, state.lrcBaseLines);
            state.lrcLoadedDuration = Math.round(audio.duration);
            state.lrcActiveIdx = -2;
            syncKaraokeLyrics(audio.currentTime || 0);
        }
    }
});
runIslandCommandLoop();

async function syncUiSettingsFromServer() {
    try {
        const res = await fetch('/api/settings/ui');
        if (!res.ok) return;
        const d = await res.json();
        const hasLocalTheme = Boolean(localStorage.getItem('rift_theme_v6'));
        const hasLocalPreset = Boolean(localStorage.getItem('rift_perf_preset_v1'));
        if (d.theme && (d.theme === 'dark' || d.theme === 'oled')) {
            if (!hasLocalTheme || d.theme !== currentThemeId) {
                applyTheme(d.theme, false);
            }
        }
        if (d.preset && (d.preset === 'performance' || d.preset === 'quality')) {
            if (!hasLocalPreset || d.preset !== currentPerfPreset) {
                applyPerformancePreset(d.preset, false, false);
            }
        }
        if (d.audio_quality && ['auto', '128', '192', '320'].includes(d.audio_quality)) {
            const hasLocalQ = Boolean(localStorage.getItem('rift_audio_quality_v1'));
            if (!hasLocalQ) applyAudioQuality(d.audio_quality, false, false);
        }
    } catch (e) {}
}

function initFallbackBanner() {
    const params = new URLSearchParams(window.location.search);
    if (params.get('app_fallback') !== '1') return;
    if (sessionStorage.getItem('rift_fb_dismissed') === '1') return;
    const banner = document.getElementById('app-fallback-banner');
    const txt = document.getElementById('afb-reason-txt');
    if (!banner) return;
    const reason = params.get('fb_reason') || '';
    if (txt) {
        if (reason === 'no_webview2') {
            txt.textContent = 'На этом ПК не найден Microsoft Edge WebView2 Runtime — Rift открыт в резервном окне. Установи WebView2 Runtime для нативного окна и Островка.';
        } else {
            txt.textContent = 'Встроенное окно WebView2 не запустилось (возможно, Windows заблокировала DLL из ZIP). Для нативного окна: Свойства ZIP → Разблокировать или установи WebView2 Runtime.';
        }
    }
    banner.style.display = 'flex';
}

function dismissFallbackBanner() {
    const banner = document.getElementById('app-fallback-banner');
    if (banner) banner.style.display = 'none';
    try { sessionStorage.setItem('rift_fb_dismissed', '1'); } catch (e) {}
}

try { const _rm = localStorage.getItem('rift_repeat_mode'); if (_rm === 'all' || _rm === 'one') state.repeatMode = _rm; } catch (e) {}
renderRepeatButtons();
applyTheme(currentThemeId, false);
applyPerformancePreset(currentPerfPreset, false, false);
initFallbackBanner();

(async function init() {
    await Promise.all([syncUiSettingsFromServer(), checkYmStatus(), fetchLibrary(), fetchOfflineList(false)]);
    renderHomeView();
})();

// ==============================================================================
// ANDROID APK BRIDGE (WebView + Native MediaSession + Back Button)
// ==============================================================================
// isAndroidApp initialized at top of file

window.riftHandleBack = function () {
    if (document.getElementById('track-menu-sheet')?.classList.contains('open')) {
        closeTrackMenu();
        return true;
    }
    const openModals = ['modal-custom-cover', 'modal-import-url', 'modal-wifi-sync', 'modal-wave-tuner', 'modal-settings', 'modal-eq', 'modal-add-pl', 'modal-create-pl'];
    for (const id of openModals) {
        if (document.getElementById(id)?.classList.contains('open')) {
            closeModal(id);
            return true;
        }
    }
    if (state.drawerMode) {
        closeDrawer();
        return true;
    }
    if (state.stageOpen) {
        closeYmStage();
        return true;
    }
    if (document.getElementById('fs-player')?.classList.contains('open')) {
        closeFullscreenPlayer();
        return true;
    }
    if (state.view !== 'home') {
        navigate('home');
        return true;
    }
    return false;
};


// ==============================================================================
// v8.2.0 — CUSTOM THEMES, WI-FI ACCOUNT SYNC (6-CHAR CODE) & SLEEP TIMER
// ==============================================================================

let customThemeState = {
    enabled: false,
    name: 'Моя тема',
    accent: '#1ed760',
    bg: '#0a0a0d',
    sidebar: '#0d0d12',
    card: '#14141a',
    text: '#f5f7fa',
    bg_image: '',
    bg_opacity: 0.25,
};

function resolveWallpaperCssUrl(rawUrl) {
    let u = String(rawUrl || '').trim();
    if (!u) return '';
    if (u.startsWith('//')) u = 'https:' + u;
    if (u.startsWith('/api/custom_media/') || u.startsWith('/api/img_proxy') || u.startsWith('data:image/')) return u;
    if (/^https?:\/\/([^/]*\.)?(googleusercontent\.com|ggpht\.com|ytimg\.com|gstatic\.com|youtube\.com)(\/|$)/i.test(u)) {
        return `/api/img_proxy?url=${encodeURIComponent(u)}`;
    }
    if (/^https?:\/\//i.test(u)) return u;
    return '';
}

function applyCustomThemeVars(ct) {
    const body = document.body;
    const root = document.documentElement;
    const imgRaw = String(ct?.bg_image || '').trim();
    const imgUrl = resolveWallpaperCssUrl(imgRaw);
    const hasColors = Boolean(ct && ct.enabled);

    const _isDarkHex = (hex) => {
        const m = String(hex || '').trim().match(/^#([0-9a-f]{6})$/i);
        if (!m) return false;
        const r = parseInt(m[1].slice(0, 2), 16);
        const g = parseInt(m[1].slice(2, 4), 16);
        const b = parseInt(m[1].slice(4, 6), 16);
        return (0.299 * r + 0.587 * g + 0.114 * b) < 72;
    };
    if (!hasColors) {
        ['--accent', '--accent-nav', '--bg', '--bg-sidebar', '--card', '--text'].forEach((v) => {
            root.style.removeProperty(v);
            body.style.removeProperty(v);
        });
    } else {
        if (ct.accent) {
            root.style.setProperty('--accent', ct.accent);
            body.style.setProperty('--accent', ct.accent);
            const navCol = _isDarkHex(ct.accent) ? '#f5f7fa' : ct.accent;
            root.style.setProperty('--accent-nav', navCol);
            body.style.setProperty('--accent-nav', navCol);
        }
        if (ct.bg) { root.style.setProperty('--bg', ct.bg); body.style.setProperty('--bg', ct.bg); }
        if (ct.sidebar) { root.style.setProperty('--bg-sidebar', ct.sidebar); body.style.setProperty('--bg-sidebar', ct.sidebar); }
        if (ct.card) { root.style.setProperty('--card', ct.card); body.style.setProperty('--card', ct.card); }
        if (ct.text) { root.style.setProperty('--text', ct.text); body.style.setProperty('--text', ct.text); }
    }

    // Фон применяется всегда, если задана картинка (даже без смены цветов и после перезапуска!)
    if (imgUrl) {
        const op = Math.max(0.1, Math.min(0.85, Number(ct?.bg_opacity ?? 0.35)));
        const topDark = (1 - op).toFixed(2);
        const botDark = Math.min(0.95, 1 - op * 0.45).toFixed(2);
        const cssVal = `linear-gradient(180deg, rgba(8,8,12,${topDark}), rgba(8,8,12,${botDark})), url("${imgUrl.replace(/"/g, '%22')}")`;
        root.style.setProperty('--custom-bg-image', cssVal);
        body.style.setProperty('--custom-bg-image', cssVal);
        body.classList.add('has-custom-wallpaper');
    } else {
        root.style.removeProperty('--custom-bg-image');
        body.style.removeProperty('--custom-bg-image');
        body.classList.remove('has-custom-wallpaper');
    }
}

function syncCustomThemeInputs(ct) {
    const elEn = document.getElementById('ct-enabled');
    if (elEn) elEn.checked = Boolean(ct.enabled);
    if (document.getElementById('ct-accent')) document.getElementById('ct-accent').value = ct.accent || '#1ed760';
    if (document.getElementById('ct-bg')) document.getElementById('ct-bg').value = ct.bg || '#0a0a0d';
    if (document.getElementById('ct-sidebar')) document.getElementById('ct-sidebar').value = ct.sidebar || '#0d0d12';
    if (document.getElementById('ct-card')) document.getElementById('ct-card').value = ct.card || '#14141a';
    if (document.getElementById('ct-text')) document.getElementById('ct-text').value = ct.text || '#f5f7fa';
    if (document.getElementById('ct-bg-image')) document.getElementById('ct-bg-image').value = ct.bg_image || '';
    const op = Number(ct.bg_opacity ?? 0.35);
    const opSl = document.getElementById('ct-bg-opacity');
    const opLbl = document.getElementById('ct-bg-op-val');
    if (opSl) opSl.value = String(op);
    if (opLbl) opLbl.textContent = `${Math.round(op * 100)}%`;
}

function readCustomThemeFromInputs() {
    const opVal = parseFloat(document.getElementById('ct-bg-opacity')?.value ?? '0.35');
    const opLbl = document.getElementById('ct-bg-op-val');
    if (opLbl && !isNaN(opVal)) opLbl.textContent = `${Math.round(opVal * 100)}%`;
    return {
        enabled: Boolean(document.getElementById('ct-enabled')?.checked),
        name: 'Моя тема',
        accent: document.getElementById('ct-accent')?.value || '#1ed760',
        bg: document.getElementById('ct-bg')?.value || '#0a0a0d',
        sidebar: document.getElementById('ct-sidebar')?.value || '#0d0d12',
        card: document.getElementById('ct-card')?.value || '#14141a',
        text: document.getElementById('ct-text')?.value || '#f5f7fa',
        bg_image: (document.getElementById('ct-bg-image')?.value || '').trim(),
        bg_opacity: isNaN(opVal) ? 0.35 : opVal,
    };
}

function previewCustomThemeFromInputs() {
    customThemeState = readCustomThemeFromInputs();
    applyCustomThemeVars(customThemeState);
}

async function loadCustomThemeOnBoot() {
    // 1. Мгновенно восстанавливаем из кэша localStorage (чтобы фон не мигал и не пропадал при старте)
    try {
        const cachedCt = JSON.parse(localStorage.getItem('rift_custom_theme_v1') || 'null');
        if (cachedCt && typeof cachedCt === 'object') {
            customThemeState = Object.assign({}, customThemeState, cachedCt);
            syncCustomThemeInputs(customThemeState);
            applyCustomThemeVars(customThemeState);
        }
    } catch (e) {}
    try {
        const cachedCovs = JSON.parse(localStorage.getItem('rift_custom_covers_v1') || 'null');
        if (cachedCovs && typeof cachedCovs === 'object') {
            state.customCovers = cachedCovs;
        }
    } catch (e) {}

    // 2. Синхронизируем с custom_theme.json на диске (если там пусто, а в localStorage был фон — досохраняем на диск!)
    try {
        const res = await fetch('/api/settings/theme/custom');
        if (res.ok) {
            const srv = await res.json();
            if (srv && typeof srv === 'object') {
                if (!srv.bg_image && customThemeState.bg_image) {
                    await fetch('/api/settings/theme/custom', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify(customThemeState),
                    }).catch(() => {});
                } else {
                    customThemeState = Object.assign({}, customThemeState, srv);
                    try { localStorage.setItem('rift_custom_theme_v1', JSON.stringify(customThemeState)); } catch (e) {}
                }
                syncCustomThemeInputs(customThemeState);
                applyCustomThemeVars(customThemeState);
            }
        }
    } catch (e) {}
    const pcNote = document.getElementById('pc-python-notice');
    if (pcNote && isAndroidApp) pcNote.style.display = 'none';
}

async function saveCustomTheme(silent = false) {
    customThemeState = readCustomThemeFromInputs();
    applyCustomThemeVars(customThemeState);
    try { localStorage.setItem('rift_custom_theme_v1', JSON.stringify(customThemeState)); } catch (e) {}
    try {
        await fetch('/api/settings/theme/custom', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(customThemeState),
        });
        if (!silent) {
            toast((customThemeState.enabled || customThemeState.bg_image) ? 'Своя тема и фон сохранены' : 'Стандартная тема возвращена');
        }
    } catch (e) {
        if (!silent) toast('Не удалось сохранить тему', true);
    }
}

async function uploadCustomWallpaperFile(e) {
    const file = e.target.files?.[0];
    if (!file) return;
    toast('Загружаем фоновую картинку...');
    try {
        const fd = new FormData();
        fd.append('file', file);
        fd.append('entity_type', 'wallpaper');
        const res = await fetch('/api/covers/upload', { method: 'POST', body: fd });
        const data = await res.json();
        if (!res.ok || !data.ok) {
            toast(data.error || 'Не удалось загрузить фон', true);
            return;
        }
        const inp = document.getElementById('ct-bg-image');
        if (inp) inp.value = data.url;
        const chk = document.getElementById('ct-enabled');
        if (chk) chk.checked = true;
        await saveCustomTheme(true);
        toast('Фоновая картинка сохранена ✓');
    } catch (err) {
        toast('Ошибка загрузки картинки фона', true);
    } finally {
        e.target.value = '';
    }
}

function copyCustomThemeCode() {
    const ct = readCustomThemeFromInputs();
    ct.enabled = true;
    const code = 'RIFT-THEME:' + btoa(unescape(encodeURIComponent(JSON.stringify(ct))));
    navigator.clipboard?.writeText(code).then(() => toast('Код темы скопирован')).catch(() => prompt('Скопируй код темы:', code));
}

function importCustomThemeCode() {
    const raw = prompt('Вставь код темы (RIFT-THEME:...):');
    if (!raw) return;
    try {
        const b64 = raw.trim().replace(/^RIFT-THEME:/i, '');
        const parsed = JSON.parse(decodeURIComponent(escape(atob(b64))));
        parsed.enabled = true;
        customThemeState = Object.assign({}, customThemeState, parsed);
        syncCustomThemeInputs(customThemeState);
        applyCustomThemeVars(customThemeState);
        saveCustomTheme();
    } catch (e) {
        toast('Неверный код темы', true);
    }
}

function resetCustomTheme() {
    customThemeState = {
        enabled: false,
        name: 'Моя тема',
        accent: '#1ed760',
        bg: '#0a0a0d',
        sidebar: '#0d0d12',
        card: '#14141a',
        text: '#f5f7fa',
        bg_image: '',
        bg_opacity: 0.25,
    };
    syncCustomThemeInputs(customThemeState);
    applyCustomThemeVars(customThemeState);
    saveCustomTheme();
}

// --- WI-FI ACCOUNT & PLAYLIST TRANSFER ---
let wifiPeerSession = { host: '', code: '' };

async function openWifiSyncModal() {
    document.getElementById('modal-wifi-sync')?.classList.add('open');
    switchWifiTab('share');
    try {
        const res = await fetch('/api/wifi/account');
        const data = await res.json();
        const codeEl = document.getElementById('wifi-my-code');
        const ipEl = document.getElementById('wifi-my-ip');
        if (codeEl) codeEl.textContent = data.code || '------';
        if (ipEl) ipEl.textContent = `Локальный адрес: ${data.ip}:${data.port}`;
    } catch (e) {
        toast('Не удалось получить код Wi-Fi', true);
    }
}

function switchWifiTab(tab) {
    ['share', 'connect', 'file'].forEach((t) => {
        document.getElementById('wtab-' + t)?.classList.toggle('active', t === tab);
        const pane = document.getElementById('wpane-' + t);
        if (pane) pane.style.display = t === tab ? 'block' : 'none';
    });
}

function copyWifiCode() {
    const code = (document.getElementById('wifi-my-code')?.textContent || '').trim();
    if (!code || code === '------') return;
    navigator.clipboard?.writeText(code).then(() => toast('Код скопирован: ' + code)).catch(() => prompt('Твой 6-значный код:', code));
}

async function refreshWifiCode() {
    try {
        const res = await fetch('/api/wifi/pair/start', { method: 'POST' });
        const data = await res.json();
        if (data.code) {
            document.getElementById('wifi-my-code').textContent = data.code;
            document.getElementById('wifi-my-ip').textContent = `Локальный адрес: ${data.ip}:${data.port}`;
            toast('Новый код готов');
        }
    } catch (e) {
        toast('Ошибка обновления кода', true);
    }
}

async function connectWifiAccount() {
    const code = (document.getElementById('wifi-code-input')?.value || '').trim().toUpperCase();
    const host = (document.getElementById('wifi-host-input')?.value || '').trim();
    if (code.length !== 6) {
        toast('Введи ровно 6 символов кода', true);
        return;
    }
    const btn = document.getElementById('btn-wifi-connect');
    if (btn) { btn.disabled = true; btn.textContent = 'Ищем устройство в Wi-Fi...'; }
    try {
        const res = await fetch('/api/wifi/pair/connect', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ code, host }),
        });
        const data = await res.json();
        if (!res.ok || !data.ok) {
            toast(data.error || 'Не удалось подключиться', true);
            return;
        }
        wifiPeerSession = { host: data.host, code };
        document.getElementById('wifi-peer-name').textContent = `${data.account_name} (${data.host})`;
        document.getElementById('wifi-peer-likes-cnt').textContent = String(data.likes_count || 0);
        const listEl = document.getElementById('wifi-peer-playlists');
        const pls = data.playlists || [];
        listEl.innerHTML = pls.length
            ? pls.map((p) => `<label class="wifi-pl-row"><input type="checkbox" class="wifi-pl-chk" value="${p.id}" checked><span>${esc(p.name)} <span style="color:var(--text-muted);">(${p.count})</span></span></label>`).join('')
            : '<div style="font-size:12px;color:var(--text-muted);padding:6px 4px;">На том устройстве пока нет плейлистов</div>';
        document.getElementById('wifi-peer-box').style.display = 'block';
        toast('Устройства связаны по Wi-Fi');
    } catch (e) {
        toast('Ошибка подключения по Wi-Fi', true);
    } finally {
        if (btn) { btn.disabled = false; btn.textContent = 'Подключиться по Wi-Fi'; }
    }
}

async function transferFromWifiPeer() {
    if (!wifiPeerSession.host || !wifiPeerSession.code) return;
    const includeLikes = Boolean(document.getElementById('wifi-chk-likes')?.checked);
    const plIds = Array.from(document.querySelectorAll('.wifi-pl-chk:checked')).map((el) => el.value);
    const btn = document.getElementById('btn-wifi-transfer');
    if (btn) { btn.disabled = true; btn.textContent = 'Перекачиваем...'; }
    try {
        const res = await fetch('/api/wifi/transfer', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                host: wifiPeerSession.host,
                code: wifiPeerSession.code,
                likes: includeLikes,
                playlist_ids: plIds,
            }),
        });
        const data = await res.json();
        if (!res.ok || !data.ok) {
            toast(data.error || 'Ошибка перекачки', true);
            return;
        }
        await fetchLibrary();
        closeModal('modal-wifi-sync');
        toast(`Готово: перенесено ${data.imported_playlists} плейлистов и ${data.imported_likes} лайков`);
    } catch (e) {
        toast('Сбой при перекачке плейлистов', true);
    } finally {
        if (btn) { btn.disabled = false; btn.textContent = 'Перекачать выбранное'; }
    }
}

// --- SLEEP TIMER (ТАЙМЕР СНА) ---
const SLEEP_STEPS = [0, 15, 30, 45, 60];
let sleepStepIdx = 0;
let sleepTimeoutId = null;
let sleepEndsAt = 0;
let sleepTickId = null;

function cycleSleepTimer() {
    sleepStepIdx = (sleepStepIdx + 1) % SLEEP_STEPS.length;
    const mins = SLEEP_STEPS[sleepStepIdx];
    if (sleepTimeoutId) { clearTimeout(sleepTimeoutId); sleepTimeoutId = null; }
    if (sleepTickId) { clearInterval(sleepTickId); sleepTickId = null; }
    const badge = document.getElementById('sleep-timer-badge');
    if (!mins) {
        sleepEndsAt = 0;
        if (badge) badge.style.display = 'none';
        updatePlayerToolsBadge();
        toast('Таймер сна выключен');
        return;
    }
    sleepEndsAt = Date.now() + mins * 60 * 1000;
    const updateBadge = () => {
        if (!badge) return;
        const left = Math.max(0, Math.ceil((sleepEndsAt - Date.now()) / 60000));
        badge.textContent = left + 'м';
        badge.style.display = left > 0 ? 'inline' : 'none';
    };
    updateBadge();
    sleepTickId = setInterval(updateBadge, 15000);
    sleepTimeoutId = setTimeout(() => {
        if (audio && !audio.paused) audio.pause();
        sleepStepIdx = 0;
        sleepEndsAt = 0;
        if (badge) badge.style.display = 'none';
        if (sleepTickId) { clearInterval(sleepTickId); sleepTickId = null; }
        toast('Таймер сна: музыка остановлена');
    }, mins * 60 * 1000);
    updatePlayerToolsBadge();
    toast(`Таймер сна: ${mins} мин`);
}

loadCustomThemeOnBoot();


// --- IMPORT PLAYLIST BY URL (YM / SOUNDCLOUD / YOUTUBE MUSIC) ---
function openImportUrlModal() {
    const inp = document.getElementById('import-url-input');
    const nm = document.getElementById('import-url-name');
    if (inp) inp.value = '';
    if (nm) nm.value = '';
    document.getElementById('modal-import-url')?.classList.add('open');
    setTimeout(() => inp?.focus(), 60);
}

async function submitImportPlaylistUrl() {
    const url = (document.getElementById('import-url-input')?.value || '').trim();
    const name = (document.getElementById('import-url-name')?.value || '').trim();
    if (!url) {
        toast('Вставь ссылку на плейлист', true);
        return;
    }
    const btn = document.getElementById('btn-import-url-go');
    if (btn) { btn.disabled = true; btn.textContent = 'Загружаем...'; }
    try {
        const res = await fetch('/api/playlists/import_url', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ url, name }),
        });
        const data = await res.json();
        if (!res.ok || !data.ok) {
            toast(data.error || 'Не удалось импортировать плейлист', true);
            return;
        }
        closeModal('modal-import-url');
        await fetchLibrary();
        toast(`Импортировано: ${data.name} (${data.imported_tracks} треков · ${data.source})`);
        if (data.playlist_id) openPlaylistView(data.playlist_id);
    } catch (e) {
        toast('Ошибка сети при импорте плейлиста', true);
    } finally {
        if (btn) { btn.disabled = false; btn.textContent = 'Импортировать'; }
    }
}


// ==============================================================================
// v8.2.6 — OFFLINE FOLDER MODE (SEPARATE FOLDER: offline_music/)
// ==============================================================================

function offlineIconDownSvg(sz = 16) {
    return `<svg width="${sz}" height="${sz}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>`;
}

function offlineIconCheckSvg(sz = 16) {
    return `<svg width="${sz}" height="${sz}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>`;
}

function fmtBytes(bytes) {
    const b = Number(bytes || 0);
    if (b < 1024) return `${b} Б`;
    if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} КБ`;
    if (b < 1024 * 1024 * 1024) return `${(b / (1024 * 1024)).toFixed(1)} МБ`;
    return `${(b / (1024 * 1024 * 1024)).toFixed(2)} ГБ`;
}

function isTrackOffline(trackId) {
    if (!trackId) return false;
    return state.offlineSet.has(String(trackId));
}

function updateOfflineCountBadges() {
    const cnt = state.offlineSet.size;
    const badge = document.getElementById('nav-offline-cnt');
    if (badge) {
        badge.textContent = String(cnt);
        badge.style.display = cnt > 0 ? 'inline-block' : 'none';
    }
}

function updateCurrentOfflineIcon() {
    const cur = getCurrentTrack();
    const downloaded = Boolean(cur && isTrackOffline(cur.id));
    const downloading = Boolean(cur && state.offlineDownloadingSet.has(cur.id));
    [
        ['btn-np-dl', 17],
        ['btn-fs-dl', 20],
        ['btn-stage-dl', 19],
    ].forEach(([id, sz]) => {
        const btn = document.getElementById(id);
        if (!btn) return;
        btn.classList.toggle('downloaded', downloaded);
        btn.classList.toggle('downloading', downloading);
        btn.title = downloaded ? 'Удалить из офлайн-папки' : 'Скачать в офлайн-папку';
        btn.innerHTML = downloaded ? offlineIconCheckSvg(sz) : offlineIconDownSvg(sz);
    });
}

function syncTrackRowOfflineButtons(trackId) {
    if (!trackId) return;
    const downloaded = isTrackOffline(trackId);
    const downloading = state.offlineDownloadingSet.has(trackId);
    document.querySelectorAll('.track-row').forEach(row => {
        if (row.dataset.tid !== trackId) return;
        const btn = row.querySelector('.tr-dl-btn');
        if (btn) {
            btn.classList.toggle('downloaded', downloaded);
            btn.classList.toggle('downloading', downloading);
            btn.title = downloaded ? 'Удалить из офлайн-папки' : 'Скачать в офлайн-папку';
            btn.innerHTML = downloaded ? offlineIconCheckSvg(15) : offlineIconDownSvg(15);
        }
        const sub = row.querySelector('.tr-sub');
        if (sub) {
            const existingDot = sub.querySelector('.offline-dot');
            if (downloaded && !existingDot) {
                const badge = sub.querySelector('.src-badge');
                const dot = document.createElement('span');
                dot.className = 'offline-dot';
                dot.title = 'Сохранено в офлайн-папке';
                if (badge) badge.after(dot);
                else sub.prepend(dot);
            } else if (!downloaded && existingDot) {
                existingDot.remove();
            }
        }
    });
    updateCurrentOfflineIcon();
}

async function fetchOfflineList(rerenderIfActive = false) {
    try {
        const res = await fetch('/api/offline/list');
        if (!res.ok) return state.offlineData;
        const data = await res.json();
        if (data && data.ok) {
            state.offlineData = data;
            state.offlineSet = new Set(data.ids || (data.tracks || []).map(t => t.id));
            updateOfflineCountBadges();
            updateCurrentOfflineIcon();
            if (rerenderIfActive && state.view === 'offline') {
                paintOfflineViewDom();
            }
        }
    } catch (e) {}
    return state.offlineData;
}

async function downloadTrackOffline(track, silent = false) {
    if (!track || !track.id) return false;
    const tid = String(track.id);
    if (track.source === 'radio') {
        if (!silent) toast('Прямой эфир радио нельзя скачать', true);
        return false;
    }
    if (state.offlineDownloadingSet.has(tid)) return false;

    state.offlineDownloadingSet.add(tid);
    syncTrackRowOfflineButtons(tid);
    if (!silent) toast(`Скачиваем в офлайн: ${track.title}...`);

    try {
        const res = await fetch('/api/offline/download', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ track }),
        });
        const data = await res.json();
        if (!res.ok || !data.ok) {
            if (!silent) toast(data.error || `Не удалось скачать «${track.title}»`, true);
            return false;
        }
        state.offlineSet.add(tid);
        updateOfflineCountBadges();
        if (!silent) {
            const sz = data.size_bytes ? ` (${fmtBytes(data.size_bytes)})` : '';
            toast(`Сохранено в офлайн: ${track.title}${sz}`);
        }
        if (state.view === 'offline') {
            await fetchOfflineList(true);
        }
        return true;
    } catch (e) {
        if (!silent) toast(`Ошибка сети при скачивании «${track.title}»`, true);
        return false;
    } finally {
        state.offlineDownloadingSet.delete(tid);
        syncTrackRowOfflineButtons(tid);
    }
}

async function deleteTrackOffline(trackId, title = '') {
    if (!trackId) return;
    const tid = String(trackId);
    try {
        const res = await fetch(`/api/offline/${encodeURIComponent(tid)}`, { method: 'DELETE' });
        const data = await res.json();
        if (!res.ok || !data.ok) {
            toast(data.error || 'Не удалось удалить файл', true);
            return;
        }
        state.offlineSet.delete(tid);
        updateOfflineCountBadges();
        syncTrackRowOfflineButtons(tid);
        toast(title ? `Удалено из офлайн-папки: ${title}` : 'Удалено из офлайн-папки');
        if (state.view === 'offline') {
            await fetchOfflineList(true);
        }
    } catch (e) {
        toast('Ошибка при удалении офлайн-файла', true);
    }
}

async function toggleTrackOffline(track) {
    if (!track || !track.id) return;
    if (isTrackOffline(track.id)) {
        if (track.source === 'local') {
            if (!confirm(`Удалить локальный файл «${track.title}» из папки offline_music?`)) return;
        }
        await deleteTrackOffline(track.id, track.title);
    } else {
        await downloadTrackOffline(track, false);
    }
}

function toggleCurrentOffline() {
    const cur = getCurrentTrack();
    if (!cur) return toast('Сначала включи любой трек', true);
    toggleTrackOffline(cur);
}

function cancelOfflineBatch() {
    if (state.offlineBatch.active) {
        state.offlineBatch.cancel = true;
        toast('Останавливаем пакетную загрузку...', true);
    }
}

async function downloadAllTracksOffline(tracks, label = 'плейлист') {
    const list = (tracks || []).filter(t => t && t.id && t.source !== 'radio' && !isTrackOffline(t.id));
    if (!list.length) {
        toast(`Все треки из «${label}» уже в офлайн-папке`);
        return;
    }
    if (state.offlineBatch.active) {
        toast('Пакетное скачивание уже идёт — дождись завершения или нажми Отмена', true);
        return;
    }
    state.offlineBatch = { active: true, done: 0, total: list.length, failed: 0, label, cancel: false };
    toast(`Скачиваем ${list.length} треков из «${label}» в офлайн-папку...`);
    if (state.view === 'offline') paintOfflineViewDom();

    for (const t of list) {
        if (state.offlineBatch.cancel) break;
        const ok = await downloadTrackOffline(t, true);
        state.offlineBatch.done++;
        if (!ok) state.offlineBatch.failed++;
        if (state.view === 'offline') paintOfflineViewDom();
    }

    const { done, total, failed, cancel } = state.offlineBatch;
    state.offlineBatch.active = false;
    await fetchOfflineList(state.view === 'offline');
    if (cancel) {
        toast(`Скачивание остановлено: сохранено ${done - failed} из ${total}`, true);
    } else if (failed > 0) {
        toast(`Готово: сохранено ${done - failed} из ${total} (ошибок: ${failed})`, true);
    } else {
        toast(`Готово! Все ${done} треков из «${label}» сохранены в офлайн-папку`);
    }
}

function downloadCurrentViewOffline(label = 'список') {
    if (!state.viewTrackList || !state.viewTrackList.length) {
        toast('Нет треков для скачивания', true);
        return;
    }
    downloadAllTracksOffline(state.viewTrackList.slice(), label);
}

async function clearAllOffline() {
    if (!confirm('Удалить все скачанные треки из офлайн-папки? (Файлы, закинутые тобой вручную, не трогаем)')) return;
    try {
        const res = await fetch('/api/offline/clear', { method: 'POST' });
        const data = await res.json();
        if (data.ok) {
            toast(`Офлайн-папка очищена (удалено: ${data.removed || 0})`);
            await fetchOfflineList(true);
        }
    } catch (e) {
        toast('Не удалось очистить офлайн-папку', true);
    }
}

async function openOfflineFolder() {
    try {
        const res = await fetch('/api/offline/open_folder', { method: 'POST' });
        const data = await res.json();
        if (data.ok) {
            toast('Открыта папка offline_music');
        } else {
            toast(data.error || `Папка: ${data.folder || 'offline_music'}`, true);
        }
    } catch (e) {
        toast('Не удалось открыть папку', true);
    }
}

function playOfflineShuffled() {
    const tracks = state.offlineData.tracks || [];
    if (!tracks.length) return;
    const copy = tracks.slice();
    for (let i = copy.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [copy[i], copy[j]] = [copy[j], copy[i]];
    }
    state.autoplayWave = false;
    playQueue(copy, 0, 'ytm');
    toast('Офлайн-папка · перемешано (автоподбор из сети выключен)');
}

function playOfflineOrdered(idx = 0) {
    const tracks = state.offlineData.tracks || [];
    if (!tracks.length) return;
    state.autoplayWave = false;
    playQueue(tracks, idx, 'ytm');
}

function paintOfflineViewDom() {
    const main = document.getElementById('main-content');
    if (!main || state.view !== 'offline') return;
    const d = state.offlineData || { tracks: [], count: 0, total_bytes: 0, folder: '', can_open_folder: false };
    const tracks = d.tracks || [];
    const batchHtml = state.offlineBatch.active ? `
        <div class="offline-batch-bar">
            <span>⬇ Скачиваем «${esc(state.offlineBatch.label)}»: <b>${state.offlineBatch.done} / ${state.offlineBatch.total}</b></span>
            <button class="btn-ghost" style="padding:5px 12px;font-size:12px;" onclick="cancelOfflineBatch()">Отмена</button>
        </div>
    ` : '';

    main.innerHTML = `
        <div class="detail-hero">
            <div class="detail-cover offline-grad">
                <svg width="68" height="68" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/><path d="M12 11v6"/><path d="M9.5 14.5L12 17l2.5-2.5"/></svg>
            </div>
            <div class="detail-meta">
                <div class="detail-type" style="color:#00f5d4;">Офлайн-режим · Отдельная папка</div>
                <h1 class="detail-title">Офлайн-папка</h1>
                <div class="detail-sub">${tracks.length} треков · ${fmtBytes(d.total_bytes || 0)} · играет без интернета</div>
                <div class="detail-actions">
                    ${tracks.length ? `<button class="btn-primary" onclick="playOfflineOrdered(0)">▶ Слушать офлайн</button>` : ''}
                    ${tracks.length > 1 ? `<button class="btn-ghost" onclick="playOfflineShuffled()">Перемешать</button>` : ''}
                    <button class="btn-ghost" onclick="renderOfflineView()">Обновить папку</button>
                    ${d.can_open_folder ? `<button class="btn-ghost" onclick="openOfflineFolder()">Открыть папку</button>` : ''}
                    ${tracks.length ? `<button class="btn-ghost danger" onclick="clearAllOffline()">Очистить</button>` : ''}
                </div>
            </div>
        </div>
        ${batchHtml}
        <div class="offline-folder-bar">
            <div>
                <div style="font-weight:700;color:var(--text);margin-bottom:2px;">Отдельная папка для офлайн-музыки</div>
                <div class="offline-folder-path">${esc(d.folder || 'offline_music')}</div>
            </div>
            <div style="font-size:11.5px;color:var(--text-sub);">Можно скачивать кнопкой <b>⬇</b> у любого трека или просто кидать свои MP3/FLAC/M4A прямо в эту папку</div>
        </div>
        ${renderTrackListHtml(tracks, {
            listKey: 'offline_folder',
            offlineView: true,
            emptyText: 'В офлайн-папке пока пусто. Нажми кнопку ⬇ рядом с любым треком или «⬇ Скачать всё» внутри плейлиста.'
        })}
    `;
}

async function renderOfflineView() {
    const main = document.getElementById('main-content');
    main.innerHTML = renderSkeletons('tracks');
    await fetchOfflineList(false);
    if (state.view !== 'offline') return;
    paintOfflineViewDom();
}


// ==============================================================================
// v8.2.7 — LIKED ALBUMS & CUSTOM COVERS EDITOR (PLAYLISTS, ARTISTS, TRACKS, ALBUMS)
// ==============================================================================

async function toggleLikeAlbumById(albumId, btnEl = null) {
    if (!albumId) return;
    const alb = state.albumCache[albumId] || (state.likedAlbums || []).find(a => a.id === albumId) || { id: albumId, title: 'Альбом' };
    try {
        const res = await fetch('/api/albums/like/toggle', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ album: alb }),
        });
        const data = await res.json();
        if (!res.ok || !data.ok) {
            toast(data.error || 'Не удалось обновить избранный альбом', true);
            return;
        }
        if (data.liked) {
            state.likedAlbumSet.add(albumId);
            toast(`Альбом в избранном: ${alb.title || albumId}`);
        } else {
            state.likedAlbumSet.delete(albumId);
            toast(`Альбом убран из избранного: ${alb.title || albumId}`);
        }
        // Синхронизируем все сердечки этого альбома на экране
        document.querySelectorAll(`.card-like-fab[data-albid="${CSS.escape(albumId)}"]`).forEach(b => {
            b.classList.toggle('liked', Boolean(data.liked));
            b.title = data.liked ? 'Убрать альбом из избранного' : 'Добавить альбом в избранное';
            const svg = b.querySelector('svg');
            if (svg) svg.setAttribute('fill', data.liked ? 'currentColor' : 'none');
        });
        const heroBtn = document.getElementById('btn-album-hero-like');
        if (heroBtn && state.activeAlbumId === albumId) {
            heroBtn.classList.toggle('liked-btn', Boolean(data.liked));
            heroBtn.textContent = data.liked ? '♥ В избранном' : '♡ В избранное';
        }
        if (btnEl && data.liked) triggerHeartPop(btnEl);
        await fetchLibrary();
        if (state.view === 'home') renderHomeView();
        else if (state.view === 'library') renderLibraryView();
    } catch (e) {
        toast('Ошибка сети при сохранении альбома', true);
    }
}

let customCoverEditCtx = { type: '', id: '', title: '', fallbackUrl: '', isRound: false };

function openCustomCoverModal(entityType, entityId, title = '', fallbackUrl = '', isRound = false) {
    if (!entityType || entityId == null || entityId === '') return;
    customCoverEditCtx = {
        type: String(entityType),
        id: String(entityId),
        title: String(title || ''),
        fallbackUrl: String(fallbackUrl || ''),
        isRound: Boolean(isRound),
    };
    const labels = {
        playlist: 'Обложка плейлиста',
        artist: 'Фото артиста / группы',
        album: 'Обложка альбома',
        track: 'Обложка трека',
    };
    const titleEl = document.getElementById('cc-modal-title');
    const subEl = document.getElementById('cc-modal-sub');
    const urlInp = document.getElementById('cc-url-input');
    const prevImg = document.getElementById('cc-preview-img');
    const existing = getCustomCoverUrl(customCoverEditCtx.type, customCoverEditCtx.id);

    if (titleEl) titleEl.textContent = labels[customCoverEditCtx.type] || 'Сменить обложку';
    if (subEl) subEl.textContent = customCoverEditCtx.title || 'Выбери файл с устройства или вставь ссылку';
    if (urlInp) urlInp.value = existing || '';
    if (prevImg) {
        prevImg.classList.toggle('round', customCoverEditCtx.isRound);
        prevImg.onerror = () => { prevImg.src = DEFAULT_COVER; };
        prevImg.src = coverImgSrc(existing || customCoverEditCtx.fallbackUrl, customCoverEditCtx.type === 'track' ? customCoverEditCtx.id : '', customCoverEditCtx.type, customCoverEditCtx.id);
    }
    const resetBtn = document.getElementById('btn-cc-reset');
    if (resetBtn) resetBtn.style.visibility = existing ? 'visible' : 'hidden';

    document.getElementById('modal-custom-cover')?.classList.add('open');
}

function editPendingTrackCover() {
    const t = state.pendingTrackForPlaylist;
    if (!t || !t.id) return toast('Трек не выбран', true);
    closeModal('modal-add-pl');
    openCustomCoverModal('track', t.id, t.title, t.cover || '', false);
}

function editCurrentTrackCover() {
    const t = getCurrentTrack();
    if (!t || !t.id) return toast('Сначала включи любой трек', true);
    openCustomCoverModal('track', t.id, t.title, t.cover || '', false);
}

function previewCustomCoverUrl() {
    const val = (document.getElementById('cc-url-input')?.value || '').trim();
    const prevImg = document.getElementById('cc-preview-img');
    if (!prevImg) return;
    if (!val) {
        prevImg.src = coverImgSrc(customCoverEditCtx.fallbackUrl);
        return;
    }
    prevImg.src = coverImgSrc(val);
}

async function handleCustomCoverFile(e) {
    const file = e.target.files?.[0];
    if (!file) return;
    const btn = document.getElementById('btn-cc-upload');
    if (btn) { btn.disabled = true; btn.textContent = 'Загружаем...'; }
    try {
        const fd = new FormData();
        fd.append('file', file);
        fd.append('entity_type', customCoverEditCtx.type);
        fd.append('entity_id', customCoverEditCtx.id);
        const res = await fetch('/api/covers/upload', { method: 'POST', body: fd });
        const data = await res.json();
        if (!res.ok || !data.ok) {
            toast(data.error || 'Не удалось загрузить картинку', true);
            return;
        }
        const key = `${customCoverEditCtx.type}:${customCoverEditCtx.id}`;
        state.customCovers[key] = data.url;
        try { localStorage.setItem('rift_custom_covers_v1', JSON.stringify(state.customCovers)); } catch (err) {}
        closeModal('modal-custom-cover');
        toast('Обложка обновлена ✓');
        refreshAfterCoverChange(customCoverEditCtx.type, customCoverEditCtx.id);
    } catch (err) {
        toast('Ошибка загрузки картинки', true);
    } finally {
        if (btn) { btn.disabled = false; btn.textContent = '🖼 Загрузить с устройства'; }
        e.target.value = '';
    }
}

async function saveCustomCoverModal() {
    const url = (document.getElementById('cc-url-input')?.value || '').trim();
    if (!url) {
        toast('Вставь ссылку или нажми «Загрузить с устройства»', true);
        return;
    }
    const btn = document.getElementById('btn-cc-save');
    if (btn) { btn.disabled = true; btn.textContent = 'Сохраняем...'; }
    try {
        const res = await fetch('/api/covers/custom', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                entity_type: customCoverEditCtx.type,
                entity_id: customCoverEditCtx.id,
                cover_url: url,
            }),
        });
        const data = await res.json();
        if (!res.ok || !data.ok) {
            toast(data.error || 'Не удалось сохранить обложку', true);
            return;
        }
        state.customCovers[data.key] = data.cover_url;
        try { localStorage.setItem('rift_custom_covers_v1', JSON.stringify(state.customCovers)); } catch (err) {}
        closeModal('modal-custom-cover');
        toast('Обложка сохранена ✓');
        refreshAfterCoverChange(customCoverEditCtx.type, customCoverEditCtx.id);
    } catch (err) {
        toast('Ошибка сохранения обложки', true);
    } finally {
        if (btn) { btn.disabled = false; btn.textContent = 'Сохранить'; }
    }
}

async function resetCustomCoverModal() {
    try {
        const res = await fetch('/api/covers/custom', {
            method: 'DELETE',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                entity_type: customCoverEditCtx.type,
                entity_id: customCoverEditCtx.id,
            }),
        });
        const data = await res.json();
        if (res.ok && data.ok) {
            delete state.customCovers[`${customCoverEditCtx.type}:${customCoverEditCtx.id}`];
            try { localStorage.setItem('rift_custom_covers_v1', JSON.stringify(state.customCovers)); } catch (err) {}
            closeModal('modal-custom-cover');
            toast('Обложка сброшена к стандартной');
            refreshAfterCoverChange(customCoverEditCtx.type, customCoverEditCtx.id);
        }
    } catch (err) {
        toast('Не удалось сбросить обложку', true);
    }
}

function refreshAfterCoverChange(etype, eid) {
    renderSidebarPlaylists();
    const cur = getCurrentTrack();
    if (etype === 'track' && cur && String(cur.id) === String(eid)) {
        const resolved = coverImgSrc(cur.cover, cur.id);
        ['np-cover', 'fs-cover', 'stage-cover'].forEach(id => {
            const el = document.getElementById(id);
            if (el) { el.dataset.riftFb = ''; el.src = resolved; }
        });
        extractDominantColor(resolved);
        pushPlayerStateToIsland(true);
    }
    if (state.view === 'home') renderHomeView();
    else if (state.view === 'library') renderLibraryView();
    else if (state.view === 'likes') renderLikesView();
    else if (state.view === 'offline') paintOfflineViewDom();
    else if (state.view === 'search') renderSearchResults();
    else if (state.view === 'playlist' && state.activePlaylistId != null) openPlaylistView(state.activePlaylistId);
    else if (state.view === 'album' && state.activeAlbumId) openAlbumView(state.activeAlbumId);
    else if (state.view === 'artist' && state.activeArtistId) openArtistView(state.activeArtistId, state.activeArtistName);
    if (state.drawerMode === 'queue') renderQueueDrawer();
}


// ==============================================================================
// v8.2.17 — TRACK STATS (PLAYS & LIKES) + COMPACT 3-DOTS MENU (PC POPOVER / MOBILE SHEET)
// ==============================================================================

let _trackMenuCtx = null;

async function fetchTrackStats(track) {
    if (!track || !track.id) return null;
    const tid = String(track.id);
    if (state.trackStatsCache[tid]) return state.trackStatsCache[tid];
    try {
        const params = new URLSearchParams();
        if (track.webpage_url) params.set('url', track.webpage_url);
        const qs = params.toString() ? `?${params.toString()}` : '';
        const res = await fetch(`/api/track/stats/${encodeURIComponent(tid)}${qs}`);
        if (!res.ok) return null;
        const data = await res.json();
        if (data && data.ok) {
            // Если в самом треке уже были plays/likes — берём максимум
            data.plays = Math.max(Number(data.plays || 0), Number(track.plays || 0));
            data.likes = Math.max(Number(data.likes || 0), Number(track.likes || 0));
            state.trackStatsCache[tid] = data;
            // Ограничиваем размер кэша
            const keys = Object.keys(state.trackStatsCache);
            if (keys.length > 160) delete state.trackStatsCache[keys[0]];
            return data;
        }
    } catch (e) {}
    return null;
}

function renderStageStatsRow(stats) {
    const row = document.getElementById('stage-stats-row');
    if (!row) return;
    if (!stats) {
        row.innerHTML = '';
        return;
    }
    const pills = [];
    if (stats.plays > 0) {
        pills.push(`<span class="stage-stat-pill tabular" title="Прослушиваний: ${stats.plays.toLocaleString('ru-RU')}">▶ ${formatCompactCount(stats.plays)}</span>`);
    }
    if (stats.likes > 0) {
        pills.push(`<span class="stage-stat-pill likes tabular" title="Лайков: ${stats.likes.toLocaleString('ru-RU')}">♥ ${formatCompactCount(stats.likes)}</span>`);
    }
    if (stats.reposts > 0) {
        pills.push(`<span class="stage-stat-pill tabular" title="Репостов: ${stats.reposts.toLocaleString('ru-RU')}">↻ ${formatCompactCount(stats.reposts)}</span>`);
    }
    if (stats.year) {
        pills.push(`<span class="stage-stat-pill tabular">${esc(stats.year)}</span>`);
    }
    row.innerHTML = pills.join('');
}

let _statsFetchTimer = null;

async function loadCurrentTrackStats(track) {
    clearTimeout(_statsFetchTimer);
    renderStageStatsRow(null);
    if (!track || !track.id || track.source === 'radio') return;
    // Показываем известные plays/likes мгновенно (из кэша или метаданных трека)
    const cached = state.trackStatsCache[track.id];
    if (cached) {
        renderStageStatsRow(cached);
        return;
    }
    if (track.plays || track.likes) {
        renderStageStatsRow({ plays: Number(track.plays || 0), likes: Number(track.likes || 0) });
    }
    // Догружаем полную статистику только если открыт Stage и с задержкой 2.8с —
    // чтобы не грузить ЦП и сеть на старте каждого трека (в меню ⋮ грузится по клику)
    if (!state.stageOpen) return;
    const targetId = track.id;
    _statsFetchTimer = setTimeout(async () => {
        if (!state.stageOpen || getCurrentTrack()?.id !== targetId) return;
        const stats = await fetchTrackStats(track);
        if (!stats || getCurrentTrack()?.id !== targetId) return;
        renderStageStatsRow(stats);
    }, 2800);
}

function playNextInQueue(track) {
    if (!track || !track.id) return;
    if (!state.queue.length || state.currentIndex < 0) {
        playQueue([track], 0);
        return;
    }
    const copy = { ...track };
    state.queue.splice(state.currentIndex + 1, 0, copy);
    if (state.shuffle) rebuildShuffleBag();
    if (state.drawerMode === 'queue') renderQueueDrawer();
    prefetchNextTrack();
    toast(`Следующим: ${track.title}`);
}

function addTrackToQueueEnd(track) {
    if (!track || !track.id) return;
    if (!state.queue.length || state.currentIndex < 0) {
        playQueue([track], 0);
        return;
    }
    state.queue.push({ ...track });
    if (state.shuffle) rebuildShuffleBag();
    if (state.drawerMode === 'queue') renderQueueDrawer();
    toast(`В очереди: ${track.title}`);
}

function buildTrackMenuStatsHtml(track, stats, loading = false) {
    const bm = badgeMeta(track.source);
    if (loading) {
        return `<span class="src-badge ${bm.cls}">${bm.text}</span><span style="font-size:11.5px;color:var(--text-muted);">Загружаю статистику...</span>`;
    }
    const plays = Number((stats && stats.plays) || track.plays || 0);
    const likes = Number((stats && stats.likes) || track.likes || 0);
    const reposts = Number((stats && stats.reposts) || 0);
    const chips = [`<span class="src-badge ${bm.cls}">${bm.text}</span>`];
    if (plays > 0) {
        chips.push(`<span class="tm-stat-chip tabular" title="${plays.toLocaleString('ru-RU')} прослушиваний">▶ ${formatCompactCount(plays)}</span>`);
    }
    if (likes > 0) {
        chips.push(`<span class="tm-stat-chip likes tabular" title="${likes.toLocaleString('ru-RU')} лайков">♥ ${formatCompactCount(likes)}</span>`);
    }
    if (reposts > 0) {
        chips.push(`<span class="tm-stat-chip tabular" title="${reposts.toLocaleString('ru-RU')} репостов">↻ ${formatCompactCount(reposts)}</span>`);
    }
    if (stats && stats.year) {
        chips.push(`<span class="tm-stat-chip tabular">${esc(stats.year)}</span>`);
    }
    if (stats && stats.genre) {
        chips.push(`<span class="tm-stat-chip">${esc(stats.genre)}</span>`);
    }
    if (stats && stats.bitrate) {
        chips.push(`<span class="tm-stat-chip">${esc(stats.bitrate)}</span>`);
    }
    let noteHtml = '';
    if (stats && stats.note) {
        noteHtml = `<div class="tm-stat-note">${esc(stats.note)}</div>`;
    } else if (!plays && !likes && track.source !== 'local') {
        noteHtml = `<div class="tm-stat-note">Статистика недоступна для этого трека</div>`;
    }
    return chips.join('') + noteHtml;
}

function runTrackMenuAction(action) {
    const ctx = _trackMenuCtx;
    closeTrackMenu();
    if (!ctx || !ctx.track) return;
    const t = ctx.track;
    if (action === 'play_next') playNextInQueue(t);
    else if (action === 'add_queue') addTrackToQueueEnd(t);
    else if (action === 'add_pl') openAddToPlaylistModal(t);
    else if (action === 'offline') toggleTrackOffline(t);
    else if (action === 'wave_track') launchWaveByTrack(t);
    else if (action === 'find_uncensored') findUncensoredForTrack(t);
    else if (action === 'go_artist') openArtistFromTrack(t.artist_id || '', t.artist);
    else if (action === 'go_album' && t.album_id) openAlbumView(t.album_id);
    else if (action === 'dislike') toggleDislikeTrack(t);
    else if (action === 'cover') openCustomCoverModal('track', t.id, t.title, t.cover || '', false);
    else if (action === 'remove_pl' && ctx.playlistId) removeTrackFromPlaylist(ctx.playlistId, t.id);
}

function closeTrackMenu() {
    _trackMenuCtx = null;
    document.getElementById('track-menu-backdrop')?.classList.remove('open');
    const sheet = document.getElementById('track-menu-sheet');
    if (sheet) {
        sheet.dataset.menuKind = '';
        sheet.classList.remove('open');
        sheet.setAttribute('aria-hidden', 'true');
    }
}

function openCurrentTrackMenu(ev) {
    const t = getCurrentTrack();
    if (!t) return toast('Сначала включи любой трек', true);
    openTrackMenuForTrack(ev, t, null);
}

function openTrackMenu(ev, listKey, idx, playlistId = null) {
    const t = getTrackFromList(listKey, idx);
    if (!t) return;
    openTrackMenuForTrack(ev, t, playlistId);
}

function openTrackMenuForTrack(ev, track, playlistId = null) {
    if (ev && typeof ev.stopPropagation === 'function') ev.stopPropagation();
    const sheet = document.getElementById('track-menu-sheet');
    const backdrop = document.getElementById('track-menu-backdrop');
    if (!sheet || !backdrop || !track) return;

    _trackMenuCtx = { track: { ...track }, playlistId: playlistId || null };
    sheet.dataset.menuKind = 'track';
    const downloaded = isTrackOffline(track.id);
    const disliked = state.dislikedSet.has(track.id);
    const cachedStats = state.trackStatsCache[track.id] || null;
    const cov = coverImgSrc(track.cover, track.id);

    sheet.innerHTML = `
        <div class="tm-head">
            <img class="tm-cover" src="${esc(cov)}" onerror="riftImgErr(this)" alt="">
            <div class="tm-meta">
                <div class="tm-title">${esc(track.title)}</div>
                <div class="tm-artist">${esc(track.artist)}</div>
            </div>
        </div>
        <div class="tm-stats-box" id="tm-stats-box">
            ${buildTrackMenuStatsHtml(track, cachedStats, !cachedStats && track.source !== 'local')}
        </div>
        <div class="tm-quick-grid">
            <button type="button" class="tm-qbtn" onclick="runTrackMenuAction('play_next')" title="Играть следующим">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="5 4 15 12 5 20 5 4"/><line x1="19" y1="5" x2="19" y2="19"/></svg>
                <span>Следом</span>
            </button>
            <button type="button" class="tm-qbtn" onclick="runTrackMenuAction('add_pl')" title="Добавить в плейлист">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
                <span>Плейлист</span>
            </button>
            <button type="button" class="tm-qbtn ${downloaded ? 'active-opt' : ''}" onclick="runTrackMenuAction('offline')" title="${downloaded ? 'Удалить из офлайн-папки' : 'Скачать офлайн'}">
                ${downloaded ? offlineIconCheckSvg(16) : offlineIconDownSvg(16)}
                <span>${downloaded ? 'Офлайн ✓' : 'Скачать'}</span>
            </button>
            <button type="button" class="tm-qbtn ${disliked ? 'danger' : ''}" onclick="runTrackMenuAction('dislike')" title="${disliked ? 'Убрать дизлайк' : 'Дизлайк'}">
                <svg width="16" height="16" viewBox="0 0 24 24" fill="${disliked ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="2"><path d="M10 15v4a3 3 0 0 0 3 3l4-9V2H5.72a2 2 0 0 0-2 1.7l-1.38 9a2 2 0 0 0 2 2.3zm7-13h2.67A2.31 2.31 0 0 1 22 4v7a2.31 2.31 0 0 1-2.33 2H17"/></svg>
                <span>Дизлайк</span>
            </button>
        </div>
        <div class="tm-sep"></div>
        <button type="button" class="tm-item" onclick="runTrackMenuAction('add_queue')">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><line x1="3" y1="6" x2="3.01" y2="6"/><line x1="3" y1="12" x2="3.01" y2="12"/><line x1="3" y1="18" x2="3.01" y2="18"/></svg>
            <span>В конец очереди</span>
        </button>
        <button type="button" class="tm-item" onclick="runTrackMenuAction('wave_track')">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M2 12h3l2-6 4 12 3-8 2 4h6"/></svg>
            <span>Волна по треку</span>
        </button>
        <button type="button" class="tm-item" onclick="runTrackMenuAction('find_uncensored')">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 9.9-1"/></svg>
            <span>Без цензуры (без VPN)</span>
        </button>
        <button type="button" class="tm-item" onclick="runTrackMenuAction('go_artist')">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>
            <span>К исполнителю</span>
        </button>
        ${track.album_id ? `
        <button type="button" class="tm-item" onclick="runTrackMenuAction('go_album')">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="3"/></svg>
            <span>К альбому</span>
        </button>` : ''}
        <button type="button" class="tm-item" onclick="runTrackMenuAction('cover')">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="8.5" cy="8.5" r="1.5"/><polyline points="21 15 16 10 5 21"/></svg>
            <span>Сменить обложку</span>
        </button>
        ${playlistId ? `
        <div class="tm-sep"></div>
        <button type="button" class="tm-item danger" onclick="runTrackMenuAction('remove_pl')">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/></svg>
            <span>Удалить из плейлиста</span>
        </button>` : ''}
    `;

    const anchorRect = (ev && ev.currentTarget && ev.currentTarget.getBoundingClientRect && ev.type !== 'contextmenu')
        ? ev.currentTarget.getBoundingClientRect()
        : null;
    const anchorX = (ev && typeof ev.clientX === 'number') ? ev.clientX : window.innerWidth / 2;
    const anchorY = (ev && typeof ev.clientY === 'number') ? ev.clientY : window.innerHeight / 2;

    const placeMenu = () => {
        if (window.innerWidth > 840) {
            const vw = window.innerWidth;
            const vh = window.innerHeight;
            const menuW = sheet.offsetWidth || 264;
            const menuH = Math.min(sheet.scrollHeight || 380, vh - 20);
            let x = anchorRect ? (anchorRect.right - menuW) : anchorX;
            let y = anchorRect ? (anchorRect.bottom + 6) : anchorY;
            // Если кнопка в нижней части экрана — открываем меню вверх над ней
            if (y + menuH > vh - 10) {
                y = anchorRect ? (anchorRect.top - menuH - 6) : (vh - menuH - 10);
            }
            if (x + menuW > vw - 10) x = vw - menuW - 10;
            if (x < 10) x = 10;
            if (y + menuH > vh - 10) y = vh - menuH - 10;
            if (y < 10) y = 10;
            sheet.style.left = `${Math.round(x)}px`;
            sheet.style.top = `${Math.round(y)}px`;
        } else {
            sheet.style.left = '';
            sheet.style.top = '';
        }
    };

    sheet.scrollTop = 0;
    backdrop.classList.add('open');
    sheet.classList.add('open');
    sheet.setAttribute('aria-hidden', 'false');
    placeMenu();

    // Догружаем актуальную статистику трека (прослушивания + лайки) и пересчитываем позицию, чтобы низ не обрезался
    if (!cachedStats && track.source !== 'local') {
        const openedTid = track.id;
        fetchTrackStats(track).then((stats) => {
            if (!_trackMenuCtx || _trackMenuCtx.track.id !== openedTid) return;
            const stBox = document.getElementById('tm-stats-box');
            if (stBox) {
                stBox.innerHTML = buildTrackMenuStatsHtml(track, stats, false);
                placeMenu();
            }
        });
    }
}

window.addEventListener('resize', () => {
    if (document.getElementById('track-menu-sheet')?.classList.contains('open')) closeTrackMenu();
});


// ==============================================================================
// v8.2.21 — PLAYER TOOLS 3-DOTS MENU (SLEEP TIMER, EQ, STAGE, LYRICS DRAWER)
// ==============================================================================

function getSleepTimerLabel() {
    if (!sleepEndsAt || sleepEndsAt <= Date.now()) return 'Выкл';
    const left = Math.max(1, Math.ceil((sleepEndsAt - Date.now()) / 60000));
    return `${left} мин`;
}

function updatePlayerToolsBadge() {
    const btn = document.getElementById('btn-player-tools');
    if (!btn) return;
    const hasSleep = Boolean(sleepEndsAt && sleepEndsAt > Date.now());
    const hasEq = Boolean(typeof isEqNonFlat === 'function' && isEqNonFlat());
    const hasActive = hasSleep || hasEq || state.stageOpen || state.drawerMode === 'lyrics';
    btn.classList.toggle('active', hasActive);
    btn.classList.toggle('has-badge', hasSleep);
}

function runPlayerToolAction(action) {
    if (action === 'sleep') {
        cycleSleepTimer();
        const stLbl = document.getElementById('tm-sleep-val');
        const stBtn = document.getElementById('tm-sleep-btn');
        const active = Boolean(sleepEndsAt && sleepEndsAt > Date.now());
        if (stLbl) stLbl.textContent = getSleepTimerLabel();
        if (stBtn) stBtn.classList.toggle('active-opt', active);
        return;
    }
    if (action === 'quality') {
        cycleAudioQuality();
        const qLbl = document.getElementById('tm-quality-val');
        const qBtn = document.getElementById('tm-quality-btn');
        if (qLbl) qLbl.textContent = getAudioQualityLabel(state.audioQuality);
        if (qBtn) qBtn.classList.toggle('active-opt', state.audioQuality !== 'auto');
        return;
    }
    closeTrackMenu();
    if (action === 'eq') openEqModal();
    else if (action === 'stage') toggleYmStage();
    else if (action === 'lyrics') toggleDrawer('lyrics');
    else if (action === 'queue') toggleDrawer('queue');
}

function openPlayerToolsMenu(ev) {
    if (ev && typeof ev.stopPropagation === 'function') ev.stopPropagation();
    const sheet = document.getElementById('track-menu-sheet');
    const backdrop = document.getElementById('track-menu-backdrop');
    if (!sheet || !backdrop) return;

    // Если меню инструментов уже открыто — повторный клик закрывает его
    if (sheet.classList.contains('open') && sheet.dataset.menuKind === 'player_tools') {
        closeTrackMenu();
        return;
    }

    _trackMenuCtx = null;
    sheet.dataset.menuKind = 'player_tools';

    const sleepOn = Boolean(sleepEndsAt && sleepEndsAt > Date.now());
    const eqOn = Boolean(typeof isEqNonFlat === 'function' && isEqNonFlat());
    const stageOn = Boolean(state.stageOpen);
    const lyrOn = state.drawerMode === 'lyrics';

    sheet.innerHTML = `
        <div class="tm-tools-head">Инструменты плеера</div>
        <button type="button" id="tm-quality-btn" class="tm-item ${state.audioQuality !== 'auto' ? 'active-opt' : ''}" onclick="runPlayerToolAction('quality')">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 20V10M18 20V4M6 20v-4"/></svg>
            <span style="flex:1;">Качество звука</span>
            <span id="tm-quality-val" class="tm-right-tag tabular">${esc(getAudioQualityLabel(state.audioQuality))}</span>
        </button>
        <button type="button" id="tm-sleep-btn" class="tm-item ${sleepOn ? 'active-opt' : ''}" onclick="runPlayerToolAction('sleep')">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>
            <span style="flex:1;">Таймер сна</span>
            <span id="tm-sleep-val" class="tm-right-tag tabular">${esc(getSleepTimerLabel())}</span>
        </button>
        <button type="button" class="tm-item ${eqOn ? 'active-opt' : ''}" onclick="runPlayerToolAction('eq')">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/><line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/><line x1="17" y1="16" x2="23" y2="16"/></svg>
            <span style="flex:1;">Эквалайзер (EQ)</span>
            <span class="tm-right-tag">${eqOn ? 'ВКЛ' : 'E'}</span>
        </button>
        <button type="button" class="tm-item ${stageOn ? 'active-opt' : ''}" onclick="runPlayerToolAction('stage')">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 1a3 3 0 0 0-3 3v8a3 3 0 0 0 6 0V4a3 3 0 0 0-3-3z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="23"/></svg>
            <span style="flex:1;">Экран с текстом</span>
            <span class="tm-right-tag">${stageOn ? 'Открыт' : 'L'}</span>
        </button>
        <button type="button" class="tm-item ${lyrOn ? 'active-opt' : ''}" onclick="runPlayerToolAction('lyrics')">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 6h16M4 12h10M4 18h14"/></svg>
            <span style="flex:1;">Боковая шторка текста</span>
            <span class="tm-right-tag">${lyrOn ? 'Открыта' : ''}</span>
        </button>
    `;

    const anchorRect = (ev && ev.currentTarget && ev.currentTarget.getBoundingClientRect)
        ? ev.currentTarget.getBoundingClientRect()
        : null;

    sheet.scrollTop = 0;
    backdrop.classList.add('open');
    sheet.classList.add('open');
    sheet.setAttribute('aria-hidden', 'false');

    if (window.innerWidth > 840) {
        const vw = window.innerWidth;
        const vh = window.innerHeight;
        const menuW = sheet.offsetWidth || 264;
        const menuH = Math.min(sheet.scrollHeight || 220, vh - 20);
        let x = anchorRect ? (anchorRect.right - menuW) : (vw - menuW - 14);
        let y = anchorRect ? (anchorRect.top - menuH - 8) : (vh - menuH - 94);
        if (x + menuW > vw - 10) x = vw - menuW - 10;
        if (x < 10) x = 10;
        if (y < 10) y = 10;
        sheet.style.left = `${Math.round(x)}px`;
        sheet.style.top = `${Math.round(y)}px`;
    } else {
        sheet.style.left = '';
        sheet.style.top = '';
    }
}


function findUncensoredForTrack(track) {
    if (!track) return;
    const cleanTitle = String(track.title || '').replace(/\s*[\(\[]\s*(?:clean|censored|radio\s*edit|edited|без\s*мата|версия\s*без\s*мата)[^\)\]]*[\)\]]/ig, '').trim();
    const primaryArt = String(track.artist || '').split(/,|&|feat\.|ft\./i)[0].trim();
    const q = `${primaryArt} ${cleanTitle}`.trim() || cleanTitle || primaryArt;
    if (!q) return;
    closeYmStage();
    closeFullscreenPlayer();
    searchInput.value = q;
    searchClear.classList.add('show');
    state.searchQuery = q;
    state.searchTab = 'uncensored';
    state.view = 'search';
    setActiveNav('search');
    runSearch();
    toast(`Ищем без цензуры: ${q}`);
}
