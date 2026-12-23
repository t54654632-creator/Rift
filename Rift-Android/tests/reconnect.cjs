const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const src=fs.readFileSync(__dirname+'/../app/src/main/python/web/static/js/player.js','utf8');
const run=(name)=>vm.runInContext(src.slice(src.indexOf('function '+name+'(')).split('\n}')[0]+'\n}',ctx);
let timers=[],metadata,plays=0;
const ctx=vm.createContext({audio:{duration:100,paused:true,load(){},play(){plays++;return Promise.resolve()},addEventListener(e,cb){metadata=cb},removeEventListener(){}},
state:{userPaused:false},getCurrentTrack:()=>({source:'ytm',id:'a'}),buildStreamUrl:()=>'/a',
clearStallWatchdog(){},clearTimeout(){},setTimeout(cb){timers.push(cb);return cb},recoverInterruptedStream(){ctx.recovered=true}});
run('reconnectCurrentTrackAtPos');
ctx.reconnectCurrentTrackAtPos(20,true);
for(const t of timers.slice())t();
assert.ok(ctx.recovered,'metadata timeout should trigger a bounded retry');
ctx.state.userPaused=true;metadata();assert.equal(plays,0,'pause must survive a late metadata event');
ctx.state.userPaused=false;ctx.reconnectCurrentTrackAtPos(20,true);metadata();
assert.equal(ctx.audio.currentTime,20);assert.equal(plays,1);
