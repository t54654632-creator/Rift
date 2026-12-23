import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import fs from 'node:fs';
import {tmpdir} from 'node:os';
import {setTimeout as delay} from 'node:timers/promises';
const dir=fs.mkdtempSync(tmpdir()+'/rift-net-');
const port=32000+Math.floor(Math.random()*10000);
const child=spawn(process.argv[2]||'./Rift.exe',['--server',String(port)],{env:{...process.env,RIFT_DATA_DIR:dir},stdio:'inherit'});
try{
await delay(700);
const get=route=>fetch('http://127.0.0.1:'+port+'/api/'+route);
const result=await (await get('search?tab=tracks&q=Daft%20Punk')).json();
assert.ok(result.tracks?.some(t=>t.title&&t.id.length===11&&t.artist),result.error||'No YTM results');
console.log('YTM',result.tracks.length,result.tracks[0].title);
if(process.argv.includes('--catalog')){
for (let uri of ['artist/'+result.tracks[0].artist_id,'album/'+result.tracks[0].album_id,'home','search?tab=sc&q=Daft%20Punk','lyrics/test?artist=Daft%20Punk&title=One%20More%20Time']){
let x=await (await get(uri)).json();console.log(uri,x.error||x.tracks?.length||x.trending?.length||x.sc_tracks?.length||x.lyrics?.length||0)}
}
}finally{child.kill();await delay(200);fs.rmSync(dir,{recursive:true,force:true,maxRetries:3})}
