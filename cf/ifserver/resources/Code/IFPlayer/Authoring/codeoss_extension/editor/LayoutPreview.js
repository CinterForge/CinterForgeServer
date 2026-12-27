/* Read-only layout preview model; the editor cursor is the sole selection. */
(function(C) {
    'use strict';
    const xyz = v => Array.isArray(v) && v.length===3 && v.every(Number.isSafeInteger);
    // Parse offsets as well as values. JSON.parse alone loses record boundaries.
    function parseLayout(text) {
        const value=JSON.parse(text), spans=[];
        let i=0;
        const ws=()=>{while(/\s/.test(text[i]||'') && i<text.length)i++;};
        const str=()=>{const a=i++;while(i<text.length){const ch=text[i++];if(ch==='\\')i++;else if(ch==='"')break;}return JSON.parse(text.slice(a,i));};
        const scan=(path,depth=0,keyStart=null)=>{
            if(depth>128)throw new Error('Layout nesting limit');
            ws();const start=i;
            if(text[i]==='{'){
                i++;ws();while(text[i]!=='}'){
                    const keyOffset=i,key=str();ws();i++;scan([...path,key],depth+1,keyOffset);ws();if(text[i]!==',')break;i++;ws();
                }i++;
            }else if(text[i]==='['){
                i++;ws();let n=0;while(text[i]!==']'){scan([...path,n++],depth+1);ws();if(text[i]!==',')break;i++;ws();}i++;
            }else if(text[i]==='"')str();
            else while(i<text.length && !/[\s,}\]]/.test(text[i]))i++;
            if((path.length===2 && ['places','people','things'].includes(path[0])) ||
               (path[0]==='construction' && ['fills','regions','grids'].includes(path[1]) &&
                (path.length===4 && typeof path[3]==='number' || path.length===3 && text[start]==='{'))){
                spans.push({id:JSON.stringify(path),path,start:keyStart??start,end:i});
            }
        };
        scan([]);
        const rows=spans.map(s=>({...s,row:s.path.reduce((v,k)=>v?.[k],value),kind:s.path[0]==='construction'?s.path[1]:s.path[0],name:s.path[0]==='construction'?s.path.slice(2).join('/'):s.path[1]}));
        return {value,rows,paths:[...new Set(rows.map(r=>r.row?.path).filter(p=>typeof p==='string'))]};
    }
    function selectedRecord(model,offset){return model.rows.find(r=>offset>=r.start && offset<r.end)?.id || null;}
    function shape(row,kind,geometry,anchor){
        const [x,y,z]=anchor;
        if(row.path){
            const g=geometry[row.path];
            if(!g?.size)return {x,y,z,w:0,h:0,d:0,unknown:true,error:g?.error||'Schematic dimensions unavailable'};
            const scale=row.scale_xyz||[1,1,1];
            if(!xyz(scale)||scale.some(v=>v<=0)||scale[1]!==1||![0,90,180,270].includes(row.rotation||0))return {x,y,z,w:0,h:0,d:0,unknown:true,error:'Unsupported rotation or scale'};
            let [w,h,d]=g.size.map((v,i)=>v*scale[i]);
            if([90,270].includes(row.rotation))[w,d]=[d,w];
            const grade=row.source_grade_y??(row.include_air?0:g.min_y);
            if(!Number.isInteger(grade)||grade<0||grade>=h)return {x,y,z,w:0,h:0,d:0,unknown:true,error:'Source grade unavailable or invalid'};
            return {x:x-Math.floor(w/2),y:y-grade,z:z-Math.floor(d/2),w,h,d,anchor,grade};
        }
        if(kind==='people')return {x,y,z,w:0,h:0,d:0,anchor,point:true};
        if(row.object)return {x,y,z,w:1,h:1,d:1,anchor,nominal:true};
        return {x,y,z,w:0,h:0,d:0,point:true,anchor};
    }
    function modelGeometry(parsed,geometry,offset){
        const records=[],issues=[];
        for(const r of parsed.rows){
            const row=r.row;
            if(!row||typeof row!=='object')continue;
            const record={id:r.id,name:r.name,kind:r.kind,rotation:row.rotation??row.yaw??0,boxes:[]};
            if(['fills','regions'].includes(r.kind)){
                const a=row.from,b=row.to;
                if(!Array.isArray(a)||!Array.isArray(b)||a.length!==3||b.length!==3||![a[0],a[2],b[0],b[2]].every(Number.isSafeInteger))continue;
                const y=Number.isSafeInteger(a[1])?a[1]:null, end=Number.isSafeInteger(b[1])?b[1]:null;
                record.boxes.push({x:Math.min(a[0],b[0]),z:Math.min(a[2],b[2]),w:Math.abs(a[0]-b[0])+1,d:Math.abs(a[2]-b[2])+1,y:y===null||end===null?y:Math.min(y,end),h:y===null||end===null?null:Math.abs(end-y)+1,fromY:a[1],toY:b[1]});
                record.air=/(^|:)air(?:\[|$)/.test(row.block||'');
            }else if(r.kind==='grids'){
                const a=row.from,b=row.to||a,step=[row.xStep??1,row.yStep??1,row.zStep??1];
                if(!xyz(a)||!xyz(b)||!xyz(step)||step.some((v,i)=>v<=0||a[i]>b[i]))continue;
                const counts=b.map((v,i)=>Math.floor((v-a[i])/step[i])+1),total=counts.reduce((n,v)=>n*v,1);
                // Top projection needs one box per XZ point, not every Y copy.
                const sample=Math.max(1,Math.ceil(Math.sqrt(counts[0]*counts[2]/4096)));
                if(sample>1)issues.push(r.name+': grid display sampled');
                for(let zi=0;zi<counts[2];zi+=sample)for(let xi=0;xi<counts[0];xi+=sample){
                    const s=shape(row,r.kind,geometry,[a[0]+xi*step[0],a[1],a[2]+zi*step[2]]);record.boxes.push(s);
                }
                record.grid={from:a,to:b,step,counts,total,prototype:shape(row,r.kind,geometry,a)};
            }else if(xyz(row.anchor))record.boxes.push(shape(row,r.kind,geometry,row.anchor));
            for(const b of record.boxes){if(b.error){issues.push(r.name+': '+b.error);break;}}
            if(record.boxes.length)records.push(record);
        }
        return {records,selected:selectedRecord(parsed,offset),issues:[...new Set(issues)],bounds:parsed.value.overall_xz};
    }
    C.layoutPreview={parseLayout,selectedRecord,modelGeometry};
})(globalThis.CinterForgeCode);
