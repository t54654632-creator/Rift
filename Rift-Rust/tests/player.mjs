import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import fs from 'node:fs';
import {setTimeout as delay} from 'node:timers/promises';
import {tmpdir} from 'node:os';
const dir=fs.mkdtempSync(tmpdir()+'/rift-test-');
fs.mkdirSync(dir+'/offline_music');
fs.writeFileSync(dir+'/offline_music/Тест - Музыка.mp3','0123456789');
const port=32000+Math.floor(Math.random()*10000);
const child=spawn(process.argv[2]||'./Rift.exe',['--server',String(port)],{env:{...process.env,RIFT_DATA_DIR:dir},stdio:'inherit'});
const url='http://127.0.0.1:'+port;
const get=(p,b,m=b?'POST':'GET')=>fetch(url+'/api/'+p,{method:m,headers:{'Content-Type':'application/json'},body:JSON.stringify(b)});
const api=async(...args)=>{const r=await get(...args);const v=await r.json();assert.ok(r.ok,JSON.stringify(v));return v};
try{
let ready=false;
for(let i=0;i<80&&child.exitCode===null;i++){try{ready=(await api('health')).ok;if(ready)break}catch{}await delay(100)}
assert.ok(ready,'Rift HTTP server must start and return health');
assert.match(await (await fetch(url)).text(),/player.js/);
const track={id:'abcdefghijk',artist:'Группа',title:'Трек',duration:42,source:'ytm'};
assert.deepEqual((await api('library')).likes,[]);
assert.equal((await api('likes/toggle',{track})).liked,true);
assert.equal((await api('dislikes/toggle',{track})).disliked,true);
assert.deepEqual((await api('library')).likes,[]);
await api('likes/toggle',{track});
await api('history',{track});
let pl=await api('playlists',{name:'Моя музыка'});
for(let i=0;i<2;i++)await api('playlists/'+pl.id+'/tracks',{track});
const exp=await api('library/export');
assert.equal(exp.history[0].id,track.id);
assert.equal(exp.playlists[0].tracks.length,1);
await api('playlists/'+pl.id,undefined,'DELETE');
await api('library/import',exp);
let lib=await api('library');
assert.equal(lib.likes[0].title,track.title);
assert.deepEqual(lib.dislikes,[]);
assert.deepEqual(lib.playlists[0].track_ids,[track.id]);
assert.equal((await api('albums/like/toggle',{album:{id:'abc',title:'Al'}})).liked,true);
await api('settings/ui',{theme:'dark'});assert.equal((await api('settings/ui')).theme,'dark');
await api('player/state',{id:'xyz'});assert.equal((await api('player/state')).id,'xyz');
await api('player/command',{cmd:'next'});assert.equal((await api('player/commands')).commands[0].cmd,'next');
let list=await api('offline/list');assert.equal(list.count,1);
let stream=url+'/api/stream/'+list.ids[0];
for(let [range,status,data] of [['bytes=3-5',206,'345'],['bytes=-2',206,'89'],['bytes=10-',416,'']]){
let r=await fetch(stream,{headers:{range}});assert.equal(r.status,status);assert.equal(await r.text(),data)}
assert.equal((await fetch(url+'/api/library',{headers:{Origin:'https://example.com'}})).status,403);
assert.ok(!(await get('img_proxy?url=http://127.0.0.1/')).ok);
assert.equal((await api('offline/clear',{})).ok,true);
assert.ok(fs.existsSync(dir+'/offline_music/Тест - Музыка.mp3'));
const account=await api("wifi/account");
assert.match(account.code,/^[A-Z0-9]{6}$/);
const share="http://127.0.0.1:"+account.port;
assert.equal((await fetch(share+"/api/library")).ok,false);
assert.equal((await fetch(share+"/api/wifi/library?code=wrong")).status,403);
const sync=await (await fetch(share+"/api/wifi/library?code="+account.code)).json();
assert.equal(sync.likes[0].id,track.id);
assert.equal(sync.playlists.length,1);
console.log('PASS library / playlist / history / island / settings / offline / range / origin');
}finally{child.kill();await delay(300);fs.rmSync(dir,{recursive:true,force:true,maxRetries:3})}
