// Shared by the native Rust desktop, the classic WebView and its browser handoff.
(function () {
'use strict';
const text = value => typeof value === 'string' ? value.trim() : '';
const list = value => Array.isArray(value) ? value : [];
const norm = value => text(value).normalize('NFKC').toLowerCase().replace(/ё/g,'е').replace(/[^\p{L}\p{N}]+/gu,'');
const artistKey = value => norm(text(value).split(/, | feat\.? | ft\.? /i)[0]);
const titleKey = value => norm(text(value).replace(/\s*[(\[](?:feat|ft)\.?\s.+?[)\]]/gi,''));
const playlistPattern = /^[a-zA-Z0-9]{22}$/;
function playlistId(input) {
    const raw = text(input);
    let id = raw.match(/^spotify:playlist:([\da-zA-Z]+)$/)?.[1];
    if (!id) {
        let u;
        try { u = new URL(raw); } catch { return ''; }
        if (u.origin !== 'https://open.spotify.com' || u.username || u.password) return '';
        id = u.pathname.match(/^\/(?:intl-[a-zA-Z-]+\/)?(?:embed\/)?playlist\/([a-zA-Z0-9]+)\/?$/)?.[1];
    }
    return playlistPattern.test(id || '') ? id : '';
}
function newCollection() {
    return {likes:[], albums:[], playlists:[], skipped:[], unavailable:0};
}
function item(raw, kind='track') {
    if (!raw || (raw.type && raw.type !== kind)) return null;
    const artist = text(raw.artists?.[0]?.name) || text(raw.artistName) || text(raw.artist);
    const title = text(raw.name) || text(raw.trackName) || text(raw.track) || text(raw.title) ||
        (kind === 'album' ? text(raw.albumName) || text(raw.album) : '');
    if (!artist || !title) return null;
    const album = text(raw.album?.name) || text(raw.albumName) || text(raw.album);
    const uri = text(raw.uri) || text(raw.trackUri) || text(raw.albumUri);
    const id = text(raw.id) || uri.split(':')[2];
    return {artist,title,album,kind,duration:Math.round(Number(raw.duration_ms||0)/1000),
        id:playlistPattern.test(id || '') ? id : ''};
}
function collect(out, dest, raw, kind) {
    const v=item(raw,kind);
    if(v) dest.push(v); else out.unavailable++;
}
function fromFiles(files) {
    const out=newCollection();
    for(const doc of files) {
        if (!doc || typeof doc !== 'object' || doc.app==='Rift') continue;
        for(const t of list(doc.tracks)) collect(out,out.likes,t?.track && typeof t.track==='object' ? t.track : t);
        for(const a of list(doc.albums)) collect(out,out.albums,typeof a?.album==='object' ? a.album : a,'album');
        for(const pl of list(doc.playlists)) {
            if (!pl?.name || !Array.isArray(pl.items)) continue;
            const tracks=[];
            for (const row of pl.items) collect(out,tracks,row?.track || row?.item);
            const ref=(text(pl.uri)||text(pl.playlistUri)).split(':').pop();
            out.playlists.push({name:text(pl.name),id:playlistPattern.test(ref)?ref:'',tracks});
        }
    }
    return out;
}
// Always rebuild page URLs from validated IDs. Never forward a bearer token to a next URL.
async function pages(get, path, visit) {
    let offset=0;
    while(true) {
        const page=await get(path+'?limit=50&offset='+offset);
        if(!Array.isArray(page.items)) throw new Error('В ответе Spotify нет списка. Проверьте доступ к медиатеке.');
        for(const v of page.items) visit(v);
        if(!page.next) return;
        if(!page.items.length) throw new Error('Spotify вернул пустую страницу. Попробуйте позже.');
        offset+=page.items.length;
    }
}
async function fromSpotify(get, id, rename, status) {
    const out=newCollection();
    const me=await get('me');
    if(!me.id) throw new Error('Не удалось определить владельца аккаунта.');
    let playlists=[];
    if(id) {
        if(!playlistPattern.test(id)) throw new Error('Неверная ссылка Spotify.');
        playlists=[await get('playlists/'+id+'?fields=id,name,owner(id)')];
    } else {
        status('Читаю любимые треки…');
        await pages(get,'me/tracks',v=>collect(out,out.likes,v?.track));
        status('Читаю сохранённые альбомы…');
        await pages(get,'me/albums',v=>collect(out,out.albums,v?.album,'album'));
        await pages(get,'me/playlists',v=>{if(v) playlists.push({id:v.id,name:v.name,owner:v.owner})});
    }
    let n=0;
    for(const p of playlists) {
        status('Плейлисты · '+(++n)+' из '+playlists.length);
        if(!p?.id || !playlistPattern.test(p.id) || p.owner?.id!==me.id) {
            if(id) throw new Error('Для переноса нужен ваш плейлист. Сохраните треки в свой плейлист Spotify и вставьте его ссылку.');
            out.skipped.push(text(p?.name)||'Недоступный плейлист');
            continue;
        }
        const tracks=[];
        try {
            await pages(get,'playlists/'+p.id+'/items',v=>collect(out,tracks,v?.item || v?.track));
            out.playlists.push({id:p.id,name:text(rename)||text(p.name)||'Spotify',tracks});
        } catch(e) {
            if(id || ![403,404].includes(e.status)) throw e;
            out.skipped.push(text(p.name));
        }
    }
    return out;
}
function identity(t) {
    return t.kind+'|'+(t.id || [artistKey(t.artist), titleKey(t.title), norm(t.album), t.duration].join('|'));
}
function best(src, options) {
    const artist=artistKey(src.artist), title=titleKey(src.title);
    if(!artist || !title) return null;
    let found=null, rank=-Infinity;
    for(const t of options) {
        if(!t?.id || !['ym','ytm'].includes(t.source) || titleKey(t.title)!==title || artistKey(t.artist)!==artist) continue;
        const diff=src.duration && t.duration ? Math.abs(t.duration-src.duration) : 0;
        if(diff>Math.max(7,src.duration*.04)) continue;
        const score=(src.album && norm(src.album)===norm(t.album)?20:0)+(t.duration?3:0)-diff;
        if(score>rank) {rank=score;found=t}
    }
    return found;
}
async function resolveAll(input, library, ym, request, status, signal, previous) {
    const unique=new Map();
    for(const v of [...input.likes,...input.albums,...input.playlists.flatMap(p=>p.tracks)]) unique.set(identity(v),v);
    const work=[...unique.values()];
    if(!work.length) throw new Error('Нет музыкальных треков или альбомов для переноса. Проверьте файлы и доступ к плейлистам.');
    const known=new Map();
    for(const t of [...list(library.likes),...list(library.history),...list(library.liked_albums)]) {
        const k=titleKey(t.title);
        if(!known.has(k)) known.set(k,[]);
        known.get(k).push(t);
    }
    const albums=new Set(list(library.liked_albums).map(t=>t.id));
    const results=new Map();
    let done=0, cursor=0;
    async function worker() {
        while(cursor<work.length) {
            signal.throwIfAborted();
            const t=work[cursor++], album=t.kind==='album';
            let hit=previous?.get(identity(t))?.hit || best(t,(known.get(titleKey(t.title))||[]).filter(v=>albums.has(v.id)===album));
            let failed=false;
            for(const tab of [...(ym?['ym']:[]),album?'albums':'tracks']) {
                if(hit) break;
                try {
                    const q=t.artist+' '+t.title;
                    if(/^https?:\/\//i.test(q)) break;
                    const d=await request(q,tab);
                    hit=best(t,list(album?d.albums:tab==='ym'?d.ym_tracks:d.tracks));
                } catch(e) {signal.throwIfAborted();failed=true}
            }
            results.set(identity(t),{original:t, hit, failed:failed&&!hit});
            status(++done, work.length);
        }
    }
    await Promise.all([worker(),worker()]);
    return results;
}
function plan(input,results,library) {
    const matched=t=>results.get(identity(t))?.hit;
    const clean=items=>Array.from(new Map(items.map(matched).filter(Boolean).map(t=>[t.id,t])).values());
    const likes=new Set(list(library.likes).map(t=>t.id));
    const dislikes=new Set(list(library.dislikes));
    const albums=new Set(list(library.liked_albums).map(t=>t.id));
    const payload={likes:clean(input.likes).filter(t=>!likes.has(t.id)&&!dislikes.has(t.id)),
        liked_albums:clean(input.albums).filter(t=>!albums.has(t.id)),playlists:[]};
    const updates=[], seen=new Set();
    for(const pl of input.playlists) {
        const tracks=clean(pl.tracks);
        if(!tracks.length) continue;
        const description=pl.id?'https://open.spotify.com/playlist/'+pl.id:'Импорт из Spotify';
        const k=pl.id||[pl.name,...tracks.map(t=>t.id)].join('|');
        if(seen.has(k)) continue;
        seen.add(k);
        const old=list(library.playlists).find(x=>x.description===description && (pl.id || (x.name===pl.name && x.track_ids?.join('|')===tracks.map(t=>t.id).join('|'))));
        if(!old) payload.playlists.push({name:pl.name,description,tracks});
        else {
            const ids=new Set(old.track_ids);
            for(const track of tracks) if(!ids.has(track.id)) updates.push({id:old.id,track});
        }
    }
    return {payload,updates,conflicts:clean(input.likes).filter(t=>dislikes.has(t.id)).length};
}
const base64url=bytes=>btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/g,'');
const random=()=>base64url(crypto.getRandomValues(new Uint8Array(32)));
async function pkce(verifier) {
    return base64url(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(verifier)));
}
// Read only the music lists in an account-data ZIP. No files are extracted to disk.
async function exportDocs(file) {
    const parse=s=>JSON.parse(s.replace(/^\uFEFF/,''));
    if(!/\.zip$/i.test(file.name)) {
        if(file.size>64*1024*1024) throw new Error('Файл слишком большой.');
        return [parse(await file.text())];
    }
    const tail=new DataView(await file.slice(Math.max(0,file.size-65557)).arrayBuffer());
    let end=tail.byteLength-22;
    while(end>=0 && tail.getUint32(end,true)!==0x06054b50)end--;
    if(end<0) throw new Error('Неверный ZIP.');
    const count=tail.getUint16(end+10,true), size=tail.getUint32(end+12,true), start=tail.getUint32(end+16,true);
    if(count>4096 || size>8*1024*1024 || start+size>file.size) throw new Error('Неподдерживаемый архив.');
    const cd=new DataView(await file.slice(start,start+size).arrayBuffer());
    const docs=[], decoder=new TextDecoder('utf-8',{fatal:true});
    let budget=64*1024*1024,offset=0;
    for(let i=0;i<count;i++) {
        const short=n=>cd.getUint16(offset+n,true), long=n=>cd.getUint32(offset+n,true);
        if(long(0)!==0x02014b50) throw new Error('Повреждён ZIP.');
        const name=decoder.decode(new Uint8Array(cd.buffer,offset+46,short(28)));
        const next=offset+46+short(28)+short(30)+short(32);
        if(/(?:^|\/)(?:YourLibrary|Playlists?(?:_?\d+)?)\.json$/i.test(name)) {
            const local=long(42), len=long(20), method=short(10), expected=long(24);
            if(expected>budget || len>64*1024*1024 || short(8)&1 || ![0,8].includes(method)) throw new Error('Распакуйте ZIP и выберите JSON.');
            const h=new DataView(await file.slice(local,local+30).arrayBuffer());
            if(h.getUint32(0,true)!==0x04034b50) throw new Error('Повреждён заголовок ZIP.');
            const pos=local+30+h.getUint16(26,true)+h.getUint16(28,true);
            if(pos+len>start)throw new Error('Неверный размер ZIP.');
            let stream=file.slice(pos,pos+len).stream();
            if(method===8) stream=stream.pipeThrough(new DecompressionStream('deflate-raw'));
            const reader=stream.getReader(), chunks=[];
            let bytes=0;
            while(true) {
                const {done,value}=await reader.read();
                if(done)break;
                bytes+=value.length;
                if(bytes>expected){await reader.cancel();throw new Error('Неверный размер JSON.')}
                chunks.push(value);
            }
            if(bytes!==expected)throw new Error('Неполный JSON.');
            budget-=bytes;
            docs.push(parse(await new Blob(chunks).text()));
        }
        offset=next;
    }
    if(!docs.length) throw new Error('В ZIP нет YourLibrary.json или Playlist*.json.');
    return docs;
}
if(typeof module!=='undefined' && module.exports && typeof window==='undefined') {
    module.exports={exportDocs,fromFiles,fromSpotify,playlistId,resolveAll,plan,pkce,best,identity,pages};return;
}

const external=location.pathname==='/static/spotify.html';
const rust=!external && document.getElementById('rift-spotify-js')?.dataset.native==='1';
const redirect=location.origin+(rust?'/spotify/callback':'/static/spotify.html');
const $=id=>document.getElementById('sp-'+id);
const pause=ms=>new Promise(r=>setTimeout(r,ms));
let job=null, prepared=null, input=null, results=null, shown=0, committing=false;
async function json(url, options={}) {
    const r=await fetch(url,{cache:'no-store',...options});
    const body=await r.json().catch(()=>({error:'Некорректный ответ сервера'}));
    if(!r.ok||body.error) throw new Error(typeof body.error==='string'?body.error:'Сервис временно недоступен');
    return body;
}
const post=(path,b,signal)=>json('/api/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b),signal});
const auth=(action,b={})=>post('spotify/'+action,b);
function status(msg,bad=false) {
    $('status').textContent=msg;
    $('status').style.color=bad?'#ef7979':'';
}
function showPage(name) {
    for(const k of ['setup','progress','preview','finished']) $(k).hidden=k!==name;
}
function reset() {
    if(committing) return;
    job?.abort();job=null;
    prepared=input=results=null;
    $('rows').replaceChildren();$('files').value='';
    showPage('setup'); status('');
}
function close() {
    if(committing) return;
    reset();
    if(external) $('status').textContent='Можно закрыть вкладку и вернуться в Rift.';
    else $('modal').close();
}
function launch(url='',name='') {
    reset();
    $('url').value=url;
    $('name').value=name;
    $('id').value=localStorage.getItem('rift.spotify.client')||'';
    $('setup-details').open=false;
    $('modal').showModal();
    changeMode();
    if(playlistId(url) && rust) openPreview();
    if(url&&!playlistId(url)) status('Используй полную ссылку open.spotify.com/playlist/… или spotify:playlist:…',true);
}
function changeMode(){
    const one=!!$('url').value.trim();
    $('name').hidden=!one;
    $('preview-link').hidden=!one;
    $('login').classList.toggle('sp-cta',!one);
    $('login').textContent=one?'Войти для закрытого плейлиста':'Войти и перенести медиатеку';
    $('browser').hidden=true;
}
function fail(e) {
    if(e.name==='AbortError') return;
    showPage('setup');
    status(e.message==='Failed to fetch'?'Нет соединения. Проверьте доступ к Spotify и запустите Rift.':e.message,true);
}
function begin(){
    job?.abort();job=new AbortController();
    showPage('progress');$('meter').removeAttribute('value');
    return job.signal;
}
function saveClient(id) {localStorage.setItem('rift.spotify.client',id)}
function setupLink(key,href) {
    const a=$(key); a.href=href;
    if(rust) a.onclick=e=>{e.preventDefault();auth(key).catch(fail)};
}
async function openPreview(){
    const id=playlistId($('url').value);
    if(!id) return status('Вставьте полную ссылку open.spotify.com/playlist/…',true);
    const signal=begin();
    status('Читаю открытый плейлист Spotify…');
    try {
        const d=await post('spotify/preview',{id},signal);
        if(signal.aborted) return;
        const c=newCollection(), tracks=[];
        for(const row of list(d.items)) collect(c,tracks,row);
        c.playlists.push({id,name:($('name').value.trim()||text(d.name)||'Spotify').slice(0,80),tracks});
        c.publicCount=d.items.length;
        await match(c,signal);
    } catch(e) { if(!signal.aborted) fail(e) }
}
async function login() {
    const id=$('id').value.trim(), url=$('url').value.trim(), name=$('name').value.trim();
    if(url&&!playlistId(url)) throw new Error('Вставьте полную ссылку на свой плейлист Spotify.');
    if(!/^[a-f\d]{32}$/i.test(id)) {
        $('setup-details').open=true;$('id').focus();
        throw new Error('Для входа нужен Client ID. Открытый плейлист можно перенести по ссылке без входа.');
    }
    saveClient(id);
    if(!rust&&!external) {
        const link=redirect+'#'+new URLSearchParams({id,url,name});
        $('browser').hidden=false;
        $('link').href=link;
        $('copy').onclick=()=>navigator.clipboard.writeText(link).then(()=>status('Адрес скопирован. Откройте его в браузере на этом ПК.')).catch(()=>prompt('Скопируйте адрес',link));
        status('Оставьте Rift открытым. Перенос продолжится в браузере.');
        $('link').click();
        return;
    }
    const signal=begin();
    const flow={id,url,name,verifier:random(),state:random(),started:Date.now()};
    const args={client_id:id,code_challenge:await pkce(flow.verifier),state:flow.state};
    status('Подтвердите доступ в открывшемся браузере…');
    if(external) {
        sessionStorage.setItem('rift.spotify.flow',JSON.stringify(flow));
        const params=new URLSearchParams({...args,redirect_uri:redirect,response_type:'code',code_challenge_method:'S256',
            scope:url?'playlist-read-private':'playlist-read-private user-library-read'});
        location.assign('https://accounts.spotify.com/authorize?'+params);
        return;
    }
    await auth('authorize',{...args,playlist_only:!!url});
    const cancel=()=>auth('cancel',{state:flow.state}).catch(()=>{});
    if(signal.aborted){cancel();return}
    signal.addEventListener('abort',cancel,{once:true});
    try {
        while(Date.now()-flow.started<600000) {
            await pause(900);signal.throwIfAborted();
            const r=await auth('poll',{state:flow.state});
            signal.throwIfAborted();
            if(r.waiting) continue;
            if(r.denied || !r.code) throw new Error('Вход отменён. Изменений нет.');
            return exchange(flow,r.code,signal);
        }
        throw new Error('Время входа истекло. Начните заново.');
    } finally {signal.removeEventListener('abort',cancel)}
}
async function exchange(flow,code,signal) {
    status('Получаю доступ к спискам Spotify…');
    const r=await fetch('https://accounts.spotify.com/api/token',{method:'POST',redirect:'error',
        referrerPolicy:'no-referrer',signal,body:new URLSearchParams({grant_type:'authorization_code',
        code,code_verifier:flow.verifier,client_id:flow.id,redirect_uri:redirect})});
    if(!r.ok) throw new Error('Вход не завершён. Проверьте Client ID и Redirect URI в приложении Spotify.');
    const {access_token:token}=await r.json();
    if(!token) throw new Error('Нет доступа к Spotify.');
    async function get(path) {
        for(let i=0;i<3;i++) {
            signal.throwIfAborted();
            const res=await fetch('https://api.spotify.com/v1/'+path,{signal,redirect:'error',
                cache:'no-store',referrerPolicy:'no-referrer',headers:{Authorization:'Bearer '+token}});
            if(res.ok) return res.json();
            const seconds=Math.max(1,Number(res.headers.get('Retry-After')||3));
            if(res.status===429 && i<2 && seconds<=60) {
                status('Лимит Spotify. Повтор через '+seconds+' с…');
                await pause(seconds*1000);continue;
            }
            const msg={401:'Войдите в Spotify заново.',403:'Нет доступа. Проверьте список пользователей приложения в Spotify Dashboard.',
                404:'Плейлист недоступен. Используйте свой плейлист или выгрузку Spotify.',429:'Лимит запросов Spotify. Повторите позже.'};
            throw Object.assign(new Error(msg[res.status]||'Ошибка Spotify ('+res.status+').'),{status:res.status});
        }
    }
    const collection=await fromSpotify(get,playlistId(flow.url),flow.name,status);
    signal.throwIfAborted();
    await match(collection,signal);
}
async function match(collection,signal,previous) {
    input=collection;
    const library=await json('/api/library',{signal});
    const sources=await json('/api/sources/status',{signal}).catch(()=>({}));
    const request=(q,tab)=>json('/api/search?'+new URLSearchParams({q,tab}),{signal:AbortSignal.any([signal,AbortSignal.timeout(30000)])});
    status('Ищу совпадения в каталогах…');
    const found=await resolveAll(input,library,!!sources.ym?.enabled,request,(n,total)=>{
        if(signal.aborted) return;
        $('meter').max=total;$('meter').value=n;
        status((input.publicCount?input.playlists[0].name+' · ':'')+'Проверено '+n+' из '+total);
    },signal,previous);
    signal.throwIfAborted();
    results=found;
    const current=await json('/api/library',{signal});
    signal.throwIfAborted();
    prepared=plan(input,results,current);
    const {payload:p,updates,conflicts}=prepared;
    const missed=[...results.values()].filter(r=>!r.hit);
    const count=p.likes.length+p.liked_albums.length+p.playlists.length+updates.length;
    $('summary').textContent='Новые лайки · '+p.likes.length+'   /   Альбомы · '+p.liked_albums.length+'   /   Плейлисты · '+p.playlists.length;
    $('note').textContent=[
        input.publicCount?input.playlists[0].name+' · Spotify показал '+input.publicCount+' поз. В длинных плейлистах может быть видна только часть списка.':'',
        'Совпадений '+(results.size-missed.length)+' из '+results.size,
        updates.length?'Дополнений в плейлисты · '+updates.length:'',
        input.skipped.length?'Пропущено чужих или недоступных плейлистов · '+input.skipped.length:'',
        input.unavailable?'Недоступно или не музыка · '+input.unavailable:'',
        conflicts?'Сохранено дизлайков · '+conflicts:'',
        missed.some(t=>t.failed)?'Часть запросов завершилась ошибкой сети':'',
    ].filter(Boolean).join(' · ');
    $('commit').disabled=!count;
    $('missing').disabled=!missed.length;
    $('missing').checked=false;
    $('retry').hidden=$('save-list').hidden=!missed.length;
    renderRows(true);
    showPage('preview');
    status(count?'Сверьте совпадения перед добавлением.':'Добавлять нечего. Совпадений нет или всё уже в медиатеке.');
}
function renderRows(restart) {
    if(restart){shown=0;$('rows').replaceChildren();$('rows').scrollTop=0}
    const entries=[...results.values()].filter(r=>!$('missing').checked||!r.hit);
    for(const {original:t,hit,failed} of entries.slice(shown,shown+80)) {
        const row=document.createElement('div'), label=document.createElement('span'), tag=document.createElement('b');
        label.textContent=(t.kind==='album'?'Альбом · ':'')+t.artist+' — '+t.title;
        tag.textContent=hit?(hit.source==='ym'?'ЯМ':'YTM'):failed?'Сбой поиска':'Не найдено';
        if(hit) label.title=hit.artist+' — '+hit.title+' · '+(hit.album||'');
        row.append(label,tag);$('rows').append(row);
    }
    shown+=80;$('more').hidden=shown>=entries.length;
}
async function commit(){
    if(!prepared||committing)return;
    committing=true;
    $('commit').disabled=true;$('back').disabled=true;
    status('Сохраняю выбранные совпадения…');
    try{
        const {payload:p,updates}=plan(input, results, await json('/api/library'));
        // Apply in small transactions so large libraries stay below local request limits.
        for(const key of ['likes','liked_albums','playlists']) {
            const size=key==='playlists'?1:300;
            for(let i=0;i<p[key].length;i+=size)
                await post('library/import',{[key]:p[key].slice(i,i+size)});
        }
        for(const {id,track} of updates) await post('playlists/'+id+'/tracks',{track});
        if(!external) {
            await fetchLibrary();state.tasteMixDirty=true;
            navigate('library');
        }
        showPage('finished');
        status('Добавлено лайков '+p.likes.length+' · альбомов '+p.liked_albums.length+' · плейлистов '+p.playlists.length+' · дополнений '+updates.length+'.');
        $('rows').replaceChildren();prepared=input=results=null;
    } catch(e) {
        fail(new Error('Перенос прервался. Часть треков могла сохраниться. Повторите импорт, чтобы добавить оставшиеся. '+e.message));
    } finally {committing=false;$('back').disabled=false;$('commit').disabled=false}
}

if (new URLSearchParams(location.search).get('android')==='1' || window.RiftAndroid) return;
const modal=document.createElement('dialog');
modal.id='sp-modal';
modal.setAttribute('aria-labelledby','sp-title');
modal.innerHTML=`
<style>
#sp-modal{box-sizing:border-box;width:min(520px,94vw);max-height:92dvh;background:#131619;color:#f5f7f8;border:1px solid #34383c;border-radius:22px;padding:24px;font:14px/1.5 "Segoe UI",sans-serif;box-shadow:0 24px 80px #0008;overflow:auto;text-align:left;color-scheme:dark;margin:auto;user-select:text}
#sp-modal::backdrop{background:#05070ac7;backdrop-filter:blur(6px)}
#sp-modal [hidden]{display:none!important}
#sp-modal *{box-sizing:border-box;letter-spacing:normal}
#sp-modal h2{font-size:23px;margin:0;font-weight:720;line-height:1.3}
#sp-modal small,#sp-modal p,#sp-modal details,#sp-note{display:block;color:#aab3ba;font-size:13px;margin:10px 0}
#sp-modal button,#sp-modal input[type=text],#sp-modal input[type=url]{width:100%;border:1px solid #363d43;border-radius:12px;background:#1f2429;color:#f6fafb;font:inherit;padding:10px 13px;margin:4px 0}
#sp-modal input[type=text],#sp-modal input[type=url]{background:#0d1013}
#sp-modal button{font-weight:600;cursor:pointer}
#sp-modal .sp-cta{background:#69e6af;color:#06251b;border-color:transparent}
#sp-modal button:disabled{opacity:.52;cursor:default}
#sp-modal button:hover:enabled{filter:brightness(1.14)}
#sp-modal a,#sp-modal summary,#sp-modal b{color:#7be6bb;cursor:pointer}
#sp-modal summary{padding:4px 0;font-weight:600}
#sp-modal .sp-row{display:flex;align-items:center;gap:12px;justify-content:space-between}
#sp-modal #sp-close{width:32px;height:32px;font-size:19px;border-radius:50%;padding:0}
#sp-modal code{display:block;background:#0d1013;padding:8px;white-space:normal;overflow-wrap:anywhere;border-radius:7px;user-select:all;color:#f6fafb;margin:6px 0}
#sp-modal #sp-status{font-size:13px;margin-top:8px;color:#c5d3d9}
#sp-modal #sp-status:empty{display:none}
#sp-modal progress{height:10px;width:100%;accent-color:#69e6af;margin-top:18px}
#sp-modal #sp-rows{max-height:32dvh;overflow:auto;margin:8px 0}
#sp-modal #sp-rows div{display:flex;gap:10px;font-size:13px;border-top:1px solid #ffffff12;padding:9px 0;align-items:center}
#sp-modal #sp-rows span{flex:1;overflow-wrap:anywhere}
#sp-modal #sp-rows b{font-size:11px;cursor:default}
#sp-modal #sp-summary{margin-top:16px;font-weight:600}
#sp-modal .sp-file{border-top:1px solid #34383c;padding-top:10px;margin-top:12px}
#sp-modal input[type=checkbox]{accent-color:#69e6af}
</style>
<div class="sp-row"><h2 id="sp-title">Перенос из Spotify</h2><button id="sp-close" aria-label="Закрыть">×</button></div>
<div id="sp-setup">
<p>Вставь ссылку на открытый плейлист без входа. Rift будет искать треки по названию и исполнителю в подключённых каталогах.</p>
<input id="sp-url" type="url" aria-label="Ссылка на плейлист" placeholder="https://open.spotify.com/playlist/…" autocomplete="off">
<input id="sp-name" type="text" placeholder="Название в Rift (необязательно)" maxlength="80" hidden>
<button id="sp-preview-link" class="sp-cta" hidden>Открыть без входа</button>
<details id="sp-setup-details"><summary>Настроить вход в Spotify</summary>
Создай приложение Web API в <a id="sp-dashboard" target="_blank" rel="noopener noreferrer">Spotify Dashboard</a>. Для личного приложения владельцу нужен Premium. В Redirect URIs добавь этот адрес и сохрани настройки.
<code id="sp-redirect"></code>
<input id="sp-id" type="text" placeholder="Client ID приложения" aria-label="Spotify Client ID" spellcheck="false" autocomplete="off">
Пароль и Client Secret вводить не нужно.</details>
<button id="sp-login" class="sp-cta">Войти и перенести медиатеку</button>
<div id="sp-browser" hidden><a id="sp-link" target="_blank" rel="noopener noreferrer">Открыть перенос в браузере</a><button id="sp-copy">Скопировать адрес</button></div>
<div class="sp-file"><button id="sp-select">Открыть архив Spotify или JSON</button>
<input id="sp-files" type="file" accept=".json,.zip,application/zip,application/json" multiple hidden>
<small>Без Client ID. Запроси <a id="sp-privacy" target="_blank" rel="noopener noreferrer">данные аккаунта Spotify</a>, выбери ZIP или файлы YourLibrary.json и Playlist*.json. В архиве Rift читает только эти списки.</small></div>
<details><summary>Какие данные использует Rift</summary>
Rift читает списки и ищет совпадения по названию и исполнителю в подключённой Яндекс Музыке и YouTube Music. Этим сервисам передаются поисковые запросы. До подтверждения медиатека не изменится. Вход временный. На ПК остаются Client ID и подтверждённые записи. Удалить Client ID можно кнопкой ниже, доступ отзывается в настройках приложений Spotify.
<button id="sp-forget">Забыть Client ID</button></details>
</div>
<div id="sp-progress" hidden><progress id="sp-meter"></progress><button id="sp-stop">Отменить</button></div>
<div id="sp-preview" hidden>
<div id="sp-summary"></div><p id="sp-note"></p>
<label><input id="sp-missing" type="checkbox"> Только ненайденные</label>
<div id="sp-rows"></div>
<button id="sp-more">Показать ещё</button>
<button id="sp-retry">Искать ненайденные ещё раз</button>
<button id="sp-save-list">Скопировать список ненайденных</button>
<div class="sp-row"><button id="sp-back">Назад</button><button id="sp-commit" class="sp-cta">Добавить в Rift</button></div>
</div>
<div id="sp-finished" hidden><p>Готово. Треки и плейлисты сохранены в Rift.</p><button id="sp-done" class="sp-cta">Готово</button></div>
<div id="sp-status" role="status" aria-live="polite"></div>`;
document.body.appendChild(modal);
modal.addEventListener('cancel',e=>{e.preventDefault();close()});
modal.addEventListener('keydown',e=>e.stopPropagation());
$('close').onclick=close;
$('done').onclick=close;
$('preview-link').onclick=openPreview;
$('url').oninput=e=>{
    changeMode();
    if(e.inputType==='insertFromPaste' && playlistId($('url').value)) openPreview();
};
$('url').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();openPreview()}};
$('redirect').textContent=redirect;
$('stop').onclick=$('back').onclick=reset;
$('more').onclick=()=>renderRows(false);
$('missing').onchange=()=>renderRows(true);
$('commit').onclick=commit;
$('forget').onclick=()=>{localStorage.removeItem('rift.spotify.client');$('id').value='';status('Client ID удалён.')};
$('retry').onclick=()=>{if(!committing) match(input,begin(),results).catch(fail)};
$('save-list').onclick=async()=>{
    const rows=[...results.values()].filter(r=>!r.hit).map(r=>r.original.artist+' — '+r.original.title);
    try{await navigator.clipboard.writeText(rows.join('\n'));status('Список скопирован.')}catch{status('Не удалось записать в буфер обмена.',true)}
};
setupLink('dashboard','https://developer.spotify.com/dashboard');
setupLink('privacy','https://www.spotify.com/account/privacy/');
$('login').onclick=()=>login().catch(fail);
$('select').onclick=()=>$('files').click();
function loadFiles(files) {
    const signal=begin();
    status('Читаю файлы…');
    Promise.all(files.map(async f=>{
        try {return await exportDocs(f)}
        catch(e) {throw new Error('Не удалось прочитать '+f.name+'. '+(e instanceof SyntaxError?'Проверьте формат JSON.':e.message))}
    })).then(groups=>{
        signal.throwIfAborted();
        const data=fromFiles(groups.flat()), ref=playlistId($('url').value);
        if($('url').value.trim()) {
            if(!ref) throw new Error('Проверьте ссылку или очистите её для переноса всей выгрузки.');
            const playlists=data.playlists.filter(p=>p.id===ref);
            if(!playlists.length) throw new Error('В выгрузке нет плейлиста с этим ID. Уберите ссылку, чтобы перенести все списки, или войдите через Spotify.');
            playlists[0].name=$('name').value.trim()||playlists[0].name;
            return match({...newCollection(),playlists},signal);
        }
        return match(data,signal);
    }).catch(e=>{if(!signal.aborted)fail(e)});
}
$('files').onchange=()=>{if($('files').files.length) loadFiles([...$('files').files])};
window.RiftSpotify={launch, fromFile(file){ launch();loadFiles([file]) },
    accepts:url=>/^(?:https?:\/\/(?:open\.spotify\.com|spotify\.link|spotify\.app\.link)(?:\/|$)|spotify:playlist:)/i.test(url)};
if(external) {
    const params=new URLSearchParams(location.search);
    const start=new URLSearchParams(location.hash.slice(1));
    history.replaceState(null,'',location.pathname);
    if(location.hostname!=='127.0.0.1') { document.body.textContent='Откройте импорт на этом ПК через Rift.';return; }
    if(params.has('code')||params.has('error')) {
        const flow=JSON.parse(sessionStorage.getItem('rift.spotify.flow')||'null');
        sessionStorage.removeItem('rift.spotify.flow');
        launch(flow?.url||'',flow?.name||'');
        if(!flow||params.get('state')!==flow.state||Date.now()-flow.started>600000) status('Ссылка устарела. Начните вход заново.',true);
        else if(params.has('error')) status('Вход отменён. Изменений нет.');
        else exchange(flow,params.get('code'),begin()).catch(fail);
    } else {
        launch(start.get('url')||'',start.get('name')||'');
        if(start.has('id')) $('id').value=start.get('id');
        if(start.has('id')) $('setup-details').open=false;
    }
} else if(!rust) {
    window.addEventListener('focus',async()=>{
        if(modal.open&&!$('browser').hidden) {
            await fetchLibrary();state.tasteMixDirty=true;
            if(state.view==='library')renderLibraryView();
        }
    });
}
})();
