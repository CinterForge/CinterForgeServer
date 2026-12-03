/* Standalone Terminal presentation. Story semantics remain in the shared VM. */
(async function(){
    const $=id=>document.getElementById(id), cfg=window.CINTERFORGE_TERMINAL_GAME;
    const transcript=$('transcript'),input=$('command'), status=$('status');
    let runtime, busy=true, history=[], historyIndex=0;
    function append(text,cls=''){if(!text)return;const p=document.createElement('p');p.className=cls;p.textContent=String(text);transcript.append(p);transcript.scrollTop=transcript.scrollHeight;}
    function storyOutput(text){append(String(text||'').replace(/(?:^|\n)>\s*$/,'').trimEnd());}
    function controls(){const live=runtime&&!runtime.ended&&!busy;input.disabled=$('send').disabled=$('save').disabled=!live;$('restore').disabled=$('restart').disabled=busy;status.textContent=busy?'Working…':live?'Ready':runtime?.ended?'Game ended':'Not running';if(live)input.focus();}
    function theme(value){document.documentElement.dataset.style=value;$('style').value=value;try{localStorage.setItem('cinterforge.terminal.style',value)}catch(_){}}
    try{const stored=localStorage.getItem('cinterforge.terminal.style');if(['terminal','amber','paper'].includes(stored))theme(stored)}catch(_){}
    $('style').addEventListener('change',e=>theme(e.target.value));
    // The generated classic bundle supplies the exact existing module graph for file://
    // and HTTP. No fetch, authoring host, RPG initialization, or external assets.
    // A virtual URL namespace is only a module lookup key, never a request.
    window.CINTERFORGE_IFPLAYER_PRESENTATION_BASE='https://terminal.invalid/';
    window.CINTERFORGE_IF_IMPORT_MODULE=url=>{const path=new URL(url,document.baseURI).pathname;const i=path.lastIndexOf('/Runtime/');if(i<0)throw Error('Unexpected runtime module: '+url);return Promise.resolve(window.CINTERFORGE_TERMINAL_MODULE('cinterforge-play/'+decodeURIComponent(path.slice(i+1))));};
    // Glulx shares the pinned Glulxe VM and Glk host used for reference Test.
    // Native SAVE/RESTORE operate on a private in-memory IFZS file, not a
    // transcript reconstruction. All VM and story bytes are embedded in Play.
    async function startGlulxe(bytes,saved){
        const decode=value=>Uint8Array.from(atob(value),c=>c.charCodeAt(0));
        if(saved&&(saved.schema!=='cinterforge.if.glulxe.native.v1'||saved.story_sha256!==cfg.sha256))throw Error('Invalid Glulxe save');
        const nativeSave=saved?decode(saved.data_base64):null;
        if(nativeSave&&(nativeSave.length<12||String.fromCharCode(...nativeSave.slice(0,4))!=='FORM'||String.fromCharCode(...nativeSave.slice(8,12))!=='IFZS'||new DataView(nativeSave.buffer).getUint32(4)+8!==nativeSave.length))throw Error('Invalid IFZS save');
        const host=new CinterGlulxeHost(bytes,cfg.filename,cfg.random_seed,nativeSave);
        const vm=await window.CinterGlulxeFactory({wasmBinary:decode(window.CINTERFORGE_GLULXE_WASM),printErr:s=>{host.error=String(s)},onAbort:s=>{host.error=String(s)}});
        vm.start({arguments:['--rngseed',String(cfg.random_seed),cfg.filename],Dialog:host.dialog(),GlkOte:host.glkOte()});
        async function wait(){
            const until=Date.now()+15000;
            while(Date.now()<until){if(host.error)throw Error(host.error);if(host.pending||host.finished)return;await new Promise(r=>setTimeout(r,20));}
            throw Error('Glulxe did not reach an input boundary');
        }
        await wait();
        const next={get ended(){return host.finished},startupOutput:host.output,
            async command(command){const before=host.output;host.submit(command);await wait();return host.output.startsWith(before)?host.output.slice(before.length):host.output;},
            async snapshot(){if(host.finished)throw Error('Game has ended');host.files.delete(cinterGlulxeSaveSlot);await this.command('save');const data=host.files.get(cinterGlulxeSaveSlot);if(!data)throw Error('Game did not produce a native save');let encoded='';for(let i=0;i<data.length;i+=8192)encoded+=String.fromCharCode(...data.subarray(i,i+8192));return {schema:'cinterforge.if.glulxe.native.v1',story_sha256:cfg.sha256,data_base64:btoa(encoded)};}};
        if(saved)next.startupOutput=await next.command('restore');
        return next;
    }
    async function start(snapshot=null){
        busy=true;controls();
        try{
            const bytes=Uint8Array.from(atob(cfg.story_base64),c=>c.charCodeAt(0));
            let next;
            if(cfg.interpreter==='glulxe')next=await startGlulxe(bytes,snapshot?.vm||null);
            else {
                window.CINTERFORGE_TERMINAL_MODULE('cinterforge-play/Runtime/Engine/Session/CinterZMachineRuntime.js');
                const host=new window.CIFBrowserHost({storyBytes:bytes,storyFileName:cfg.filename,zmachineBaseUrl:'./Runtime/Libs/ZMachine/dist/'});
                next=new window.CinterZMachineRuntime(bytes,{host,storyFileName:cfg.filename,randomSeed:cfg.random_seed});
                await next.start(snapshot?.vm||null);
            }
            runtime=next;transcript.replaceChildren();history=[];historyIndex=0;
            if(snapshot){for(const line of snapshot.transcript)append(line.text,line.command?'command':'');append('Game restored.');}
            else storyOutput(runtime.startupOutput);
            if(snapshot&&runtime.startupOutput)storyOutput(runtime.startupOutput);
        }catch(e){append('Unable to start story: '+e.message);console.error(e);}
        finally{busy=false;controls();}
    }
    $('prompt').addEventListener('submit',async e=>{e.preventDefault();if(busy||!runtime||runtime.ended)return;const command=input.value;input.value='';if(command.trim()){history.push(command);historyIndex=history.length;}append('> '+command,'command');busy=true;controls();try{storyOutput(await runtime.command(command));}catch(error){append('Game error: '+error.message);console.error(error);}finally{busy=false;controls();}});
    input.addEventListener('keydown',e=>{if(e.key==='ArrowUp'||e.key==='ArrowDown'){e.preventDefault();historyIndex=Math.min(history.length,Math.max(0,historyIndex+(e.key==='ArrowUp'?-1:1)));input.value=history[historyIndex]||'';}});
    $('restart').addEventListener('click',()=>{if(!busy)$('restart-confirm').showModal();});
    $('restart-cancel').addEventListener('click',()=>$('restart-confirm').close());
    $('restart-ok').addEventListener('click',()=>{$('restart-confirm').close();if(!busy)start();});
    $('save').addEventListener('click',async()=>{if(busy)return;busy=true;controls();try{const vm=await runtime.snapshot();const data={schema:'cinterforge.terminal.save.v1',story_sha256:cfg.sha256,vm,transcript:[...transcript.children].map(p=>({text:p.textContent,command:p.classList.contains('command')}))};const url=URL.createObjectURL(new Blob([JSON.stringify(data)],{type:'application/json'}));const link=document.createElement('a');link.href=url;link.download=cfg.story_id+'.save.json';link.click();setTimeout(()=>URL.revokeObjectURL(url),10000);}catch(e){append('Save failed: '+e.message);}finally{busy=false;controls();}});
    $('restore').addEventListener('click',()=>{if(!busy)$('restore-file').click();});
    $('restore-file').addEventListener('change',async e=>{const file=e.target.files[0];e.target.value='';if(!file||busy)return;try{if(file.size>16000000)throw Error('Save file too large');const data=JSON.parse(await file.text());if(data.schema!=='cinterforge.terminal.save.v1'||data.story_sha256!==cfg.sha256||!Array.isArray(data.transcript)||!data.vm)throw Error('Save does not match this story');await start(data);}catch(error){append('Restore failed: '+error.message);}});
    await start();
})();
