// Exercise the component's actual loading effect in Svelte's client runtime,
// including the session-state replacements performed by incoming editor events.
import fs from 'node:fs';
import ts from 'typescript';
import { compileModule } from 'svelte/compiler';
import { proxy, effect_root } from 'svelte/internal/client';
import { flushSync } from 'svelte';
const source = fs.readFileSync('src/components/PreviewMosaic.svelte', 'utf8').split('<script lang="ts">')[1].split('</script>')[0];
const body = source.replace(/^\s*import .*;$/gm, '').replace('$props()', 'input');
const javascript = ts.transpileModule('import { untrack } from "svelte"; export function create(input: any) {' + body + '}', {compilerOptions:{target:ts.ScriptTarget.ESNext,module:ts.ModuleKind.ESNext}}).outputText;
fs.writeFileSync('.preview-flicker-module.mjs', compileModule(javascript, {filename:'preview.svelte.js',generate:'client'}).js.code);
const {create} = await import('../.preview-flicker-module.mjs?' + Date.now());
fs.unlinkSync('.preview-flicker-module.mjs');
let reads=0;
globalThis.fetch=async () => { reads++; return {json:async()=>({status:'OK',deck_id:'deck',slide:null,width_px:1280,height_px:720})}; };
const session=proxy({id:'a',online:true,state:{drafts:[],decks:{owned:[{deck_id:'deck',name:'deck',deck_version:1}],shared:[]},slide:null}});
const settle=async()=>{for(let i=0;i<8;i++){await Promise.resolve();flushSync();}};
let stop=effect_root(()=>create({session,href:'#'}));
flushSync();await settle();stop();
stop=effect_root(()=>create({session,href:'#'}));
flushSync();await settle();
const baseline=reads;
for(let i=0;i<5;i++){session.state={...session.state,slide:{applied_index:i}};flushSync();await settle();}
const extraReloads = reads - baseline;
session.state.decks.owned[0].deck_version += 1;
flushSync();await settle();
const revisionReloads = reads - baseline - extraReloads;
stop();
console.log(JSON.stringify({initialReads:baseline,extraPreviewReloads:extraReloads,revisionReloads,result:extraReloads===0 && revisionReloads===1?'PASS':'FAIL'}));
process.exitCode=extraReloads===0 && revisionReloads===1?0:1;
