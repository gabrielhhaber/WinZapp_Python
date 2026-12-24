"""WPPConnect: the phone is asked to keep the media key when it uploads an
expired media again (client/api_patches/src/util/mediaReuploadBridge.ts, mediaReupload.ts; #1254)."""
import shutil
import subprocess
from pathlib import Path

import pytest

UTIL = Path(__file__).resolve().parents[1] / "client/api_patches/src/util"
SOURCES = [str(UTIL / name) for name in ("mediaAddress.ts", "mediaReuploadBridge.ts", "mediaReupload.ts")]

PAGE = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const encoded=[],asked=[],downloads=[],waits=[];const {createCipheriv,createHmac,hkdfSync}=require('crypto');let pending=new Map(),answer={result:1,directPath:'/v/new'},ready=true;
const retry={encryptServerErrorReceipt:async()=>'original'};
const modules={WAWebCryptoMediaRetry:retry,
 'WAWebProtobufsMmsRetry.pb':{ServerErrorReceiptSpec:'SPEC',MediaRetryNotification$ResultType:{SUCCESS:1,NOT_FOUND:2}},
 WACryptoHkdf:{extractAndExpand:async(k,info,n)=>`${k}|${info}|${n}`},
 WABinary:{Binary:class{readByteArrayView(){return this.body}}},
 encodeProtobuf:{encodeProtobuf:(spec,body,out)=>{encoded.push([spec,body]);out.body='RECEIPT'}},
 WACryptoAesGcm:{gcmEncrypt:async(k,iv,body,aad)=>[k,iv.length,body,aad]},
 WAWebRequestMediaReuploadManager:{RequestMediaReuploadManager:{rmrRequests_TESTONLY:()=>pending,
  requestMediaReupload:m=>{asked.push(m.id.id);pending.set(m.id.id,1);return answer===null?new Promise(()=>{}):Promise.resolve(answer)}}},
 WAWebMsgKey:{fromString:id=>({id:id.split('_')[2],whole:id})},
 WAWebFrontendMsgGetters:{getMaybeChat:m=>chatKnown?{}:null}};let chatKnown=true;
const KEY=Buffer.alloc(32,7).toString('base64');
const seal=(text,key,kind)=>{const k=Buffer.from(hkdfSync('sha256',Buffer.from(key,'base64'),Buffer.alloc(32),`WhatsApp ${kind} Keys`,112));
 const c=createCipheriv('aes-256-cbc',k.subarray(16,48),k.subarray(0,16)),body=Buffer.concat([c.update(text),c.final()]);
 return Buffer.concat([body,createHmac('sha256',k.subarray(48,80)).update(k.subarray(0,16)).update(body).digest().subarray(0,10)])};
let served=seal('0123456789abcdef',KEY,'Audio');
const msg={id:{id:'M'},mediaKey:KEY,encFilehash:'E',filehash:'F',mimetype:'audio/ogg',type:'ptt',directPath:'/v/poisoned'};
const ctx=vm.createContext({URL,setTimeout:(f,ms)=>{waits.push(ms);return setTimeout(f,answer===null?1:1e6)},clearTimeout,
 crypto,Buffer,...require('crypto'),axios:{get:async url=>{downloads.push(url);return{data:served}}},window:{require:n=>{if(!ready)throw Error('module not loaded');return modules[n]},
 WPP:{whatsapp:{MsgModel:class{constructor(o){Object.assign(this,o)}}},
  chat:{getMessageById:async id=>{if(id!=='true_1@g.us_M_2@lid')throw Error('none');return msg}}}}});
for(const file of process.argv.slice(1))vm.runInContext(fs.readFileSync(file,'utf8').replaceAll('export ','').replaceAll(': any','').replaceAll(': unknown','').replaceAll('): string',')').replace(/^import .*$/mg,''),ctx);
const page={evaluate:(f,a)=>f(a)};
(async()=>{
%s
})().catch(e=>{console.error(e);process.exitCode=1});
"""


def _run(body):
    if shutil.which("node") is None:
        pytest.skip("Node unavailable")
    result = subprocess.run(["node", "-e", PAGE % body, *SOURCES],
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr


def test_every_request_of_the_page_asks_for_the_key_to_be_kept():
    _run("""
ready=false;assert.equal(ctx.installMediaReuploadInPage(),false);ready=true;
assert.equal(ctx.installMediaReuploadInPage(),true);
const patched=retry.encryptServerErrorReceipt;
assert.equal(ctx.installMediaReuploadInPage(),true);assert.equal(retry.encryptServerErrorReceipt,patched);
const sent=await retry.encryptServerErrorReceipt('K','M');
assert.deepEqual(JSON.parse(JSON.stringify(encoded)),[['SPEC',{stanzaId:'M',keepMediaKey:true}]]);
assert.equal(sent.iv.length,12);
assert.deepEqual(Array.from(sent.ciphertext),['K|WhatsApp Media Retry Notification|32',12,'RECEIPT','M']);
""")


def test_a_changed_page_falls_back_to_whatsapps_own_request():
    _run("""
ctx.installMediaReuploadInPage();modules.WACryptoAesGcm={};
assert.equal(await retry.encryptServerErrorReceipt('K','M'),'original');
""")


def test_the_file_comes_from_the_new_path_and_not_the_one_kept_from_a_failed_try():
    # the client's id carries a device port that the page's does not
    _run("""
const got=await ctx.recoverMediaFromPhone({page},'true_1@g.us_M_2:86@lid',{},null);
assert.equal(got.buffer.toString(),'0123456789abcdef');
assert.ok(retry.encryptServerErrorReceipt.__winzappKeepsKey);
assert.deepEqual(downloads,['https://mmg.whatsapp.net/v/new']);
""")


def test_a_message_the_page_does_not_hold_is_asked_with_what_the_client_knows():
    _run("""
const media={mediaKey:Buffer.from(KEY,'base64'),type:'audioMessage'};
const got=await ctx.recoverMediaFromPhone({page},'false_9@c.us_OLD',media,null);
assert.equal(got.buffer.toString(),'0123456789abcdef');assert.deepEqual(asked,['OLD']);
chatKnown=false;
assert.equal((await ctx.recoverMediaFromPhone({page},'false_9@c.us_OLD',media,null)).reason,'not_found');
assert.equal((await ctx.recoverMediaFromPhone({page},'false_9@c.us_OLD',{},null)).reason,'not_found');
assert.equal(asked.length,1);
""")


def test_a_file_encrypted_under_another_key_is_never_served():
    _run("""
served=seal('0123456789abcdef',Buffer.alloc(32,8).toString('base64'),'Audio');
assert.equal((await ctx.recoverMediaFromPhone({page},'true_1@g.us_M_2@lid',{},null)).reason,'unreadable');
assert.equal(ctx.openUploaded(Buffer.alloc(4),KEY,'ptt'),null);
assert.equal(ctx.openUploaded(seal('x',KEY,'Audio'),KEY,'poll'),null);
assert.equal(ctx.openUploaded(seal('x',KEY,'Image'),KEY,'sticker').toString(),'x');
""")


def test_what_cannot_be_recovered_says_why_and_leaves_nothing_pending():
    _run("""
const why=async()=>(await ctx.recoverMediaFromPhone({page},'true_1@g.us_M_2@lid',{},null)).reason;
answer={result:2};assert.equal(await why(),'gone');
answer={result:0};assert.equal(await why(),'failed');
pending.clear();answer=null;assert.equal(await why(),'no_answer');assert.equal(pending.size,0);
assert.match((await ctx.recoverMediaFromPhone({page:{evaluate:async()=>{throw Error('closed')}}},'x',{},null)).reason,/^failed/);
assert.equal(downloads.length,0);
""")


def test_the_phone_gets_what_is_left_of_the_clients_wait():
    _run("""
assert.deepEqual([0,20000,30000,41000,90000].map(ctx.phoneWait),[30000,30000,20000,9000,5000]);
await ctx.recoverMediaFromPhone({page},'true_1@g.us_M_2@lid',{},null);
await ctx.recoverMediaFromPhone({page},'true_1@g.us_M_2@lid',{},null,30000);
assert.deepEqual(waits,[30000,20000]);
""")


def test_an_answer_that_is_not_a_path_never_names_another_host():
    _run("""
answer={result:1,directPath:'.example.org/v/new'};
assert.equal((await ctx.recoverMediaFromPhone({page},'true_1@g.us_M_2@lid',{},null)).reason,'failed');
assert.equal(downloads.length,0);
""")
