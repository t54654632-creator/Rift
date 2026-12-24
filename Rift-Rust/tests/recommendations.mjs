import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import fs from 'node:fs';
import {tmpdir} from 'node:os';
import {setTimeout as delay} from 'node:timers/promises';
const dir=fs.mkdtempSync(tmpdir()+'/rift-feed-');
const port=32000+Math.floor(Math.random()*10000);
const child=spawn(process.argv[2]||'./Rift.exe',['--server',String(port)],{env:{...process.env,RIFT_DATA_DIR:dir},stdio:'inherit'});
const api=async(path,data)=>{
 const r=await fetch('http://127.0.0.1:'+port+'/api/'+path,data?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)}:{});
 const d=await r.json(); assert.ok(r.ok,d.error);return d;
};
try{
 await delay(700);
 const likes=Array.from({length:32},(_,i)=>({id:'ym_'+(100+i)+':1',artist:'Группа '+(i%12),title:'Город '+i,source:'ym'}));
 const dup={...likes[0],source:'ytm',id:'abcdefghijk'};
 const foreign={id:'ym_44:8',source:'ym',artist:'Band',title:'Song'};
 await api('library/import',{likes:[...likes,dup,foreign]});
 await api('dislikes/toggle',{track:likes[1]});
 await api('dislikes/toggle',{track:{...likes[2],id:'ym_102:7'}});
 const path='taste/for_you?diversity=favorite&language=russian&limit=10&exclude=ym_103:1';
 const first=(await api(path)).tracks;
 assert.equal(first.length,10,'ten cards');
 assert.ok(first.every(t=>t.source==='ym'&&t.id!==foreign.id&&likes.some(x=>x.id===t.id)),'favorites should be local and prefer YM over duplicates');
 assert.equal(new Set(first.map(t=>t.artist)).size,10,'spread artists across the row');
 assert.ok(!first.some(t=>['Город 1','Город 2','Город 3'].includes(t.title)),'excluded songs must not reappear');
 const next=(await api(path+'&refresh=1')).tracks;
 assert.ok(!next.some(t=>first.some(x=>x.title===t.title)),'refresh should prioritize unseen songs');
 const third=(await api(path+'&refresh=1')).tracks;
 assert.ok(!third.some(t=>next.some(x=>x.title===t.title)));
 assert.equal(new Set([...first,...next,...third].map(t=>t.title)).size,29,'rotate through the remaining tracks');
 const nonRu=await api('taste/for_you?diversity=favorite&language=not-russian');
 assert.deepEqual(nonRu.tracks.map(t=>t.id),[foreign.id]);
 const unliked=next[0];
 await api('likes/toggle',{track:unliked});
 const updated=await api(path.replace('limit=10','limit=60'));
 assert.ok(!updated.tracks.some(t=>t.id===unliked.id));
 console.log('PASS favorite / language / source / duplicates / dislikes / refresh / unlike / artist variety');
}finally{child.kill();await delay(200);fs.rmSync(dir,{recursive:true,force:true,maxRetries:3})}
