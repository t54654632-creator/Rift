const DEF_COV_OLED = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='80' height='80'%3E%3Crect width='80' height='80' rx='18' fill='%230d1020'/%3E%3Cpolygon points='30,22 56,40 30,58' fill='%2300f5d4'/%3E%3C/svg%3E";
const DEF_COV_DARK = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='80' height='80'%3E%3Crect width='80' height='80' rx='18' fill='%23101016'/%3E%3Cpolygon points='30,22 56,40 30,58' fill='%23cfd4df'/%3E%3C/svg%3E";
let isDarkTheme = false;
document.getElementById('cov').src = DEF_COV_OLED;

const CSS_FULL_W = 356, CSS_FULL_H = 148, CSS_FULL_R = 30;
const CSS_COMP_W = 288, CSS_COMP_H = 52,  CSS_COMP_R = 26;

let curDur = 0;
let curTime = 0;
let isPlaying = false;
let isRadio = false;
let lastVer = -1;
let isCompact = false;
let curVol = 0.9;
let isMuted = false;
let volDragging = false;

function fmt(s){ if(!s||isNaN(s)||!isFinite(s)) return '0:00'; const m=Math.floor(s/60), ss=Math.floor(s%60).toString().padStart(2,'0'); return `${m}:${ss}`; }

function syncPhysicalSize(){
    const dpr = Number(window.devicePixelRatio || 1);
    const w = isCompact ? CSS_COMP_W : CSS_FULL_W;
    const h = isCompact ? CSS_COMP_H : CSS_FULL_H;
    const r = isCompact ? CSS_COMP_R : CSS_FULL_R;
    try {
        if (window.pywebview && window.pywebview.api && window.pywebview.api.sync_size) {
            window.pywebview.api.sync_size(w, h, r, dpr);
        }
    } catch (e) {}
}

window.addEventListener('pywebviewready', () => {
    syncPhysicalSize();
    setTimeout(syncPhysicalSize, 250);
});
setTimeout(syncPhysicalSize, 350);

const islandEl = document.getElementById('island');
islandEl.addEventListener('mousedown', (e) => {
    if (e.button !== 0) return;
    if (e.target.closest('button') || e.target.closest('#prog-hit') || e.target.closest('#vol-row')) return;
    e.preventDefault();
    islandEl.classList.add('dragging');
    try {
        if (window.pywebview && window.pywebview.api && window.pywebview.api.start_drag) {
            window.pywebview.api.start_drag();
        }
    } catch (err) {}
    setTimeout(() => islandEl.classList.remove('dragging'), 200);
});

islandEl.addEventListener('wheel', (e) => {
    e.preventDefault();
    const step = e.deltaY < 0 ? 0.05 : -0.05;
    const base = isMuted ? 0 : curVol;
    const nv = Math.max(0, Math.min(1, Math.round((base + step) * 100) / 100));
    curVol = nv;
    isMuted = nv === 0;
    renderVolUi();
    sendCmd('volume', nv);
}, { passive: false });

function toggleCompact(e){
    if(e) e.stopPropagation();
    isCompact = !isCompact;
    document.body.classList.toggle('compact', isCompact);
    const ch = document.getElementById('i-chev');
    if(ch) ch.innerHTML = isCompact
        ? '<polyline points="6 9 12 15 18 9"/>'
        : '<polyline points="18 15 12 9 6 15"/>';
    syncPhysicalSize();
}

function sendCmd(cmd, value){
    const body = value !== undefined ? {cmd, value} : {cmd};
    fetch('/api/player/command', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)}).catch(()=>{});
}

document.getElementById('prog-hit').addEventListener('click', (e) => {
    e.stopPropagation();
    if(!curDur) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const r = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    sendCmd('seek', r * curDur);
});

// Кастомный плавный ползунок звука — идеально работает даже без активации окна (WS_EX_NOACTIVATE)!
const volHit = document.getElementById('vol-hit');
let _volSendTimer = null;

function renderVolUi(){
    const pct = isMuted ? 0 : Math.round(curVol * 100);
    document.getElementById('vfill').style.width = pct + '%';
    document.getElementById('vknob').style.left = pct + '%';
    document.getElementById('vol-pct').textContent = pct + '%';
    document.getElementById('v-on').style.display = pct === 0 ? 'none' : 'block';
    document.getElementById('v-off').style.display = pct === 0 ? 'block' : 'none';
    document.getElementById('b-mute').classList.toggle('muted', pct === 0);
}

function applyVolFromEvent(e){
    const rect = volHit.getBoundingClientRect();
    const r = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    curVol = Math.round(r * 100) / 100;
    isMuted = curVol === 0;
    renderVolUi();
    clearTimeout(_volSendTimer);
    _volSendTimer = setTimeout(() => sendCmd('volume', curVol), 35);
}

volHit.addEventListener('pointerdown', (e) => {
    e.stopPropagation();
    volDragging = true;
    volHit.setPointerCapture?.(e.pointerId);
    applyVolFromEvent(e);
});
volHit.addEventListener('pointermove', (e) => {
    if (!volDragging) return;
    e.stopPropagation();
    applyVolFromEvent(e);
});
volHit.addEventListener('pointerup', () => { volDragging = false; });
volHit.addEventListener('pointercancel', () => { volDragging = false; });
window.addEventListener('pointerup', () => { volDragging = false; });

const _islTcEl = document.getElementById('tc');
const _islTtEl = document.getElementById('tt');
const _islPfillEl = document.getElementById('pfill');
if (_islPfillEl) {
    _islPfillEl.style.width = '100%';
    _islPfillEl.style.transformOrigin = 'left center';
}
function renderTimeUi(){
    if (_islTcEl) _islTcEl.textContent = isRadio ? 'LIVE' : fmt(curTime);
    if (_islTtEl) _islTtEl.textContent = isRadio ? '∞' : fmt(curDur);
    const ratio = isRadio ? 1 : (curDur > 0 ? Math.max(0, Math.min(1, curTime / curDur)) : 0);
    if (_islPfillEl) _islPfillEl.style.transform = `scaleX(${ratio.toFixed(4)})`;
}

function applySnap(st){
    lastVer = Number(st.ver || 0);
    isDarkTheme = st.theme === 'dark';
    document.documentElement.classList.toggle('theme-dark', isDarkTheme);
    document.body.classList.toggle('theme-dark', isDarkTheme);
    document.body.classList.toggle('preset-performance', st.preset === 'performance');
    document.getElementById('tit').textContent = st.title || 'Rift';
    document.getElementById('art').textContent = st.artist || 'Ожидание музыки...';
    const defCov = isDarkTheme ? DEF_COV_DARK : DEF_COV_OLED;
    let rawCov = String(st.cover || '').trim();
    if (rawCov.startsWith('//')) rawCov = 'https:' + rawCov;
    const c = rawCov
        ? (/^https?:\/\/([^/]*\.)?(googleusercontent\.com|ggpht\.com|ytimg\.com|gstatic\.com|youtube\.com)(\/|$)/i.test(rawCov)
            ? `/api/img_proxy?url=${encodeURIComponent(rawCov)}${st.id ? '&tid=' + encodeURIComponent(st.id) : ''}`
            : rawCov)
        : defCov;
    const covEl = document.getElementById('cov');
    covEl.onerror = () => { if (covEl.src !== defCov) covEl.src = defCov; };
    if(covEl.dataset.src !== c){ covEl.src = c; covEl.dataset.src = c; }
    if(st.rgb) document.documentElement.style.setProperty('--dyn', st.rgb);
    isPlaying = Boolean(st.playing);
    isRadio = st.source === 'radio';
    document.body.classList.toggle('playing', isPlaying);
    document.getElementById('i-pl').style.display = isPlaying ? 'none' : 'block';
    document.getElementById('i-ps').style.display = isPlaying ? 'block' : 'none';
    curDur = Number(st.duration || 0);
    curTime = Number(st.current_time || 0);
    renderTimeUi();
    if(st.volume !== undefined && !volDragging){
        curVol = Number(st.volume);
        isMuted = Boolean(st.muted);
        renderVolUi();
    }
    const bl = document.getElementById('b-lik');
    bl.classList.toggle('liked', Boolean(st.liked));
    bl.querySelector('svg').setAttribute('fill', st.liked ? 'currentColor' : 'none');
    const bd = document.getElementById('b-dis');
    bd.classList.toggle('disliked', Boolean(st.disliked));
    bd.querySelector('svg').setAttribute('fill', st.disliked ? 'currentColor' : 'none');
}

async function stateLongPollLoop(){
    while(true){
        try {
            const url = lastVer < 0 ? '/api/player/state' : `/api/player/state?since=${lastVer}&wait=12`;
            const res = await fetch(url);
            if(res.ok) applySnap(await res.json());
            else await new Promise(r => setTimeout(r, 1500));
        } catch(e){
            await new Promise(r => setTimeout(r, 1500));
        }
    }
}

setInterval(() => {
    if(isPlaying && !isRadio && curDur > 0 && !isCompact){
        curTime = Math.min(curDur, curTime + 1);
        renderTimeUi();
    }
}, 1000);
renderVolUi();
stateLongPollLoop();
