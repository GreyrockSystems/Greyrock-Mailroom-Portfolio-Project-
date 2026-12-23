'use strict'
const $=id=>document.getElementById(id)
const each=(q,fn)=>document.querySelectorAll(q).forEach(fn)
let token=location.hash.slice(1)
if(token){sessionStorage.setItem('mailroom',token);history.replaceState(null,'','/')}
else token=sessionStorage.getItem('mailroom')||''
let rows=[],p=0,tab='studio',stage='audience',target=$('body'),pending=null,delay,historyJobs=[]
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c])
const count=n=>Number(n).toLocaleString('en-US')
function notice(msg,bad=false){
 const e=$('toast');e.hidden=false;e.classList.toggle('problem',bad);e.textContent=msg
 const box=document.querySelector('dialog[open]')||document.body
 box.append(e);clearTimeout(delay);delay=setTimeout(()=>e.hidden=true,bad?8000:3200)
}
function fail(e){notice(e.message||'Check your inputs and try again.',true)}
async function api(path,data={}){
 const res=await fetch('/'+path,{method:'POST',headers:{'Content-Type':'application/json','X-Mailroom':token},body:JSON.stringify(data)})
 if(path==='export'&&res.ok)return res.blob()
 const item=await res.json()
 if(!res.ok)throw Error(item.error)
 return item
}
const config=()=>({...Object.fromEntries(['subject','body','sender','name','address'].map(k=>[k,$(k).value.trim()])),commercial:$('commercial').checked})
function unverified(){$('connection').textContent='Unchecked';$('dot').className=''}
$('sender').oninput=$('key').oninput=unverified
$('commercial').onchange=()=>{$('businessInfo').hidden=!$('commercial').checked;preview()}
async function store(){await api('draft',{config:config()})}
function on(id,fn){$(id).onclick=async e=>{const b=e.currentTarget;b.disabled=true;try{await fn(e)}catch(e){fail(e)}finally{b.disabled=false}}}
function gotoTab(k){
 tab=k;each('.nav',b=>b.classList.toggle('sel',b.dataset.tab===k))
 $('studio').hidden=k!=='studio';$('history').hidden=k!=='history';window.scrollTo(0,0)
 if(k==='history')refresh().catch(fail)
}
each('[data-tab]',b=>b.onclick=()=>gotoTab(b.dataset.tab))
function gotoStage(s){
 if(s==='review'&&!rows.length)return notice('Import contacts before reviewing a campaign.',true)
 stage=s;each('.stage',b=>b.classList.toggle('chosen',b.dataset.stage===s))
 each('.step',el=>el.hidden=el.id!==s)
 if(s==='compose')populate()
 if(s==='review')review()
 window.scrollTo(0,0)
}
each('[data-stage]',b=>b.onclick=()=>gotoStage(b.dataset.stage))
each('.close',b=>b.onclick=()=>b.closest('dialog').close())
on('setup',()=>$('settings').showModal());on('configure',()=>$('settings').showModal())
on('forget',()=>{$('key').value='';unverified();notice('App password cleared from this tab. Active sends continue.')})
on('verify',async()=>{
 unverified()
 await api('login',{sender:$('sender').value.trim(),key:$('key').value.trim()})
 $('connection').textContent='Gmail connected';$('dot').className='ready'
})
on('saveSettings',async()=>{await store();$('settings').close();preview();if(stage==='review')review();notice('Settings saved. Your app password was not written to disk.')})
on('save',async()=>{await store();notice('Message and sender settings saved. Import your list again after a reload.')})
function loaded(data){
 rows=data.rows;p=0;$('paste').value='';$('filter').value='All contacts';$('search').value='';$('upload').value=''
 $('importer').hidden=true;$('list').hidden=false
 const c=data.counts
 $('counts').textContent=[(c.duplicates||0)+' duplicates',(c.invalid||0)+' invalid',(c.excluded||0)+' excluded'].join(' · ')
 gotoStage('audience');table()
}
on('listdownload',()=>{
 const quote=v=>{let s=String(v||'');if(/^[=+@-]/.test(s.trimStart()))s="'"+s;return '"'+s.replaceAll('"','""')+'"'}
 const lines=['email,company,first_name']
 for (const r of rows)if(!r.skip)lines.push([r.email,r.company,r.first_name].map(quote).join(','))
 const url=URL.createObjectURL(new Blob(['\uFEFF'+lines.join('\r\n')],{type:'text/csv;charset=utf-8'}))
 const a=document.createElement('a');a.href=url;a.download='selected-contacts.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),5000)
})
function confirmReplace(){return !rows.length||confirm('Replace the current contact list and its unsaved edits?')}
on('sample',async()=>{if(confirmReplace())loaded(await api('samples'))})
on('load',async()=>{if(confirmReplace())loaded(await api('parse',{text:$('paste').value}))})
on('replace',()=>{$('importer').hidden=false;$('paste').focus();window.scrollTo(0,0)})
async function readFile(file){
 if(!file||!confirmReplace())return
 if(file.size>10000000)throw Error('Use a file under 10 MB.')
 const text=await file.text()
 if(text.includes('�')||text.includes('\0'))throw Error('Save your file as UTF-8 CSV and try again.')
 loaded(await api('parse',{text}))
}
$('upload').onchange=e=>readFile(e.target.files[0]).catch(fail)
$('drop').ondragover=e=>{e.preventDefault();$('drop').classList.add('over')}
$('drop').ondragleave=()=>$('drop').classList.remove('over')
$('drop').ondrop=e=>{e.preventDefault();$('drop').classList.remove('over');readFile(e.dataTransfer.files[0]).catch(fail)}
const haveName=r=>!!r.company.trim()
$('selectAll').onchange=()=>{const value=$('selectAll').checked;rows.forEach(r=>r.skip=!value);table()}
function stats(){
 const chosen=rows.filter(r=>!r.skip),known=chosen.filter(haveName)
 $('selectAll').checked=chosen.length===rows.length;$('selectAll').indeterminate=chosen.length>0&&chosen.length<rows.length
 $('stats').innerHTML=[['Selected',chosen.length],['Provided or matched',known.filter(r=>r.source!=='Suggested').length],['Domain suggestions',known.filter(r=>r.source==='Suggested').length],['Missing names',chosen.length-known.length]].map(([key,val])=>'<div><small>'+key+'</small><strong>'+count(val)+'</strong></div>').join('')
}
function table(){
 stats()
 const query=$('search').value.toLowerCase(),filter=$('filter').value
 const ids=[]
 rows.forEach((r,i)=>{if((filter==='All contacts'||(filter==='Skipped'?r.skip:r.source===filter))&&(r.email+' '+r.company).toLowerCase().includes(query))ids.push(i)})
 const pages=Math.max(1,Math.ceil(ids.length/30));p=Math.min(p,pages-1)
 $('contacts').innerHTML=ids.slice(p*30,p*30+30).map(i=>{
  const r=rows[i]
  return '<tr data-i="'+i+'"><td><input aria-label="Include contact" type="checkbox" data-k="skip" '+(!r.skip?'checked':'')+'></td><td>'+esc(r.email)+'</td><td><input aria-label="Company" data-k="company" maxlength="180" placeholder="Enter company" value="'+esc(r.company)+'"></td><td><input aria-label="First name" data-k="first_name" maxlength="80" value="'+esc(r.first_name)+'"></td><td><span class="badge '+r.source+'">'+r.source+'</span></td></tr>'
 }).join('')||'<tr><td colspan="5">No matching contacts.</td></tr>'
 $('back').disabled=p===0;$('next').disabled=p+1>=pages;$('page').textContent=count(ids.length)+' contacts · Page '+(p+1)+' of '+pages
}
$('contacts').oninput=e=>{
 const tr=e.target.closest('tr'),r=rows[+tr.dataset.i],k=e.target.dataset.k
 r[k]=k==='skip'?!e.target.checked:e.target.value
 if(k==='company'){r.source=haveName(r)?'Edited':'Missing';const badge=tr.querySelector('span');badge.className='badge '+r.source;badge.textContent=r.source}
 stats()
}
$('back').onclick=()=>{p--;table();$('list').scrollIntoView()}
$('next').onclick=()=>{p++;table();$('list').scrollIntoView()}
$('search').oninput=$('filter').onchange=()=>{p=0;table()}
on('apply',()=>{
 const changes=new Map()
 for(const r of rows)if(r.source==='Edited'&&r.domain&&!r.skip){
  if(changes.has(r.domain)&&changes.get(r.domain)!==r.company)throw Error('Conflicting edits for '+r.domain+'. Choose one spelling first.')
  changes.set(r.domain,r.company)
 }
 let n=0
 rows.forEach(r=>{if(changes.has(r.domain)&&!['CSV','Edited'].includes(r.source)){r.company=changes.get(r.domain);r.source='Matched';n++}})
 table();notice('Updated '+n+' matching contacts. Explicit company names were kept.')
})
function populate(){
 let idx=Number($('pick').value||0)
 const opts=[]
 rows.forEach((r,i)=>{if(!r.skip)opts.push('<option value="'+i+'">'+esc(r.email)+'</option>')})
 $('pick').innerHTML=opts.join('')||'<option value="-1">Sample contact</option>'
 if(rows[idx]&&!rows[idx].skip)$('pick').value=idx
 preview()
}
function preview(){
 const c=config(),r=rows[+$('pick').value]||{email:'alex@example.com',company:'North Coast Electric',first_name:'Alex'}
 const merge=s=>esc(s.replaceAll('{{company}}',r.company.trim()||'[company missing]').replaceAll('{{first_name}}',r.first_name.trim()||'there'))
 const footer=c.commercial?'<div class="mailfoot">Advertisement from '+esc(c.name||'your business')+'<br>'+esc(c.address||'[Add mailing address in Gmail settings]')+'<br>To stop these emails, reply with “Unsubscribe”.</div>':''
 const body='<div class="paper"><p>From &nbsp; <b>'+esc(c.name||'Your name')+'</b> '+esc(c.sender)+'</p><p>To &nbsp; '+esc(r.email)+'</p><h3>'+merge(c.subject)+'</h3><div class="message">'+merge(c.body)+'</div>'+footer+'</div>'
 $('preview').innerHTML=$('lastpreview').innerHTML=body
}
$('pick').onchange=preview
for(const id of ['subject','body']){$(id).onfocus=()=>target=$(id);$(id).oninput=preview}
each('[data-insert]',b=>b.onclick=()=>{target.setRangeText(b.dataset.insert,target.selectionStart,target.selectionEnd,'end');target.focus();preview()})
function review(){
 populate()
 const c=config(),chosen=rows.filter(r=>!r.skip),needs=(c.subject+c.body).includes('{{company}}')
 const named=chosen.filter(r=>!needs||haveName(r))
 $('summary').innerHTML=[['Selected',count(chosen.length)],['Missing required names',count(chosen.length-named.length)],['Suggested spellings',count(chosen.filter(r=>r.source==='Suggested').length)],['Campaign limit','100 recipients'],['Sender',esc(c.sender||'Not configured')]].map(([k,v])=>'<div class="pair">'+k+'<b>'+v+'</b></div>').join('')
 $('namewarn').textContent=needs?'Domain suggestions are guesses. Check company spellings in Contacts before sending.':'Your current message does not contain {{company}}.'
}
const kinds={demo:'Local simulation',test:'Test email',live:'Live campaign'}
each('.run',b=>b.onclick=async()=>{
 try{
  const kind=b.dataset.kind
  const d={kind,config:config(),key:kind==='demo'?'':$('key').value.trim(),rows,preview:Number($('pick').value)}
  const result=await api('check',d)
  pending={...d,token:result.token}
  $('confirmtitle').textContent=kinds[kind]
  const extra=Object.entries(result.excluded).map(([k,n])=>k+' '+count(n)).join(' · ')
  const info={demo:'Local simulation. No data leaves this computer.',test:'One real email will be sent to your own address.',live:'Each person receives an individual message through your Gmail account. You cannot recall accepted messages.'}
  $('final').innerHTML='<div class="note"><strong>'+count(result.n)+(result.n===1?' recipient':' recipients')+'</strong><p>'+info[kind]+'</p></div><p>'+esc(extra)+'</p><p>First recipient &nbsp; '+esc(result.to)+'</p><b>'+esc(result.subject)+'</b><div class="message snippet">'+esc(result.body)+'</div>'
  $('livebox').hidden=kind!=='live';$('consent').checked=false;$('phrase').value='';$('phraseLabel').textContent='Type SEND '+result.n+' to confirm'
  $('go').textContent=kind==='live'?'Send '+count(result.n)+' emails':kind==='test'?'Send test email':'Run simulation'
  $('confirm').showModal()
 }catch(e){fail(e)}
})
$('confirm').onclose=()=>pending=null
on('go',async()=>{
 if(!pending)return
 await api('send',{...pending,consent:$('consent').checked,confirm:$('phrase').value})
 $('confirm').close();gotoTab('history')
})
async function refresh(){
 const data=await api('history')
 draw(data)
}
function draw(d){
 historyJobs=d.jobs
 $('jobnum').textContent=d.jobs.length||'';$('blocknum').textContent=count(d.suppressed)
 $('jobs').innerHTML=historyJobs.map(job=>{
 const c=job.counts
 const pending=(c.Pending||0)+(c.Declined||0)
 const done=job.total-pending-(c.Sending||0)
 const buttons=(job.status==='Running'?'<button data-change="pause">Pause</button>':job.status==='Paused'?((pending?'<button data-change="resume">Resume '+count(pending)+'</button>':'')+'<button class="quiet" data-change="cancel">Cancel pending</button>'):'')
 return '<article class="card stack" data-id="'+job.id+'"><div class="head"><div><small>'+kinds[job.kind]+' · '+new Date(job.created*1000).toLocaleString()+'</small><h2>'+esc(job.subject)+'</h2></div><span class="badge '+job.status+'">'+job.status+'</span></div><progress value="'+done+'" max="'+job.total+'"></progress><div class="head"><span>'+Object.entries(c).map(([k,n])=>esc(k)+' <b>'+count(n)+'</b>').join(' &nbsp; ')+'</span><div class="actions">'+buttons+'<button class="quiet" data-change="export">Export CSV ↓</button></div></div>'+(job.note?'<div class="note">'+esc(job.note)+'</div>':'')+'</article>'
 }).join('')||'<div class="card"><h2>No campaigns yet</h2><p>Try the built-in sample list and run a local simulation.</p></div>'
}
$('jobs').onclick=async e=>{
 const action=e.target.dataset.change
 if(!action)return
 const id=Number(e.target.closest('article').dataset.id)
 const job=historyJobs.find(j=>j.id===id)
 try{
  if(action==='export'){
   const url=URL.createObjectURL(await api('export',{id}))
   const a=document.createElement('a');a.href=url;a.download='mailroom-'+id+'.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),5000);return
  }
  if(action==='cancel'&&!confirm('Cancel the remaining unsent recipients?'))return
  let confirmation=''
  if(action==='resume'&&job.kind==='live'){
    confirmation=prompt('This resumes the original saved message. Type RESUME '+((job.counts.Pending||0)+(job.counts.Declined||0))+' to continue.')
    if(!confirmation)return
  }
  await api('change',{action,id,key:$('key').value.trim(),sender:$('sender').value.trim(),confirm:confirmation});await refresh()
 }catch(e){fail(e)}
}
on('blockopen',()=>$('blocks').showModal())
on('block',async()=>{draw(await api('suppress',{text:$('blocked').value}));$('blocked').value='';$('blocks').close();notice('Local exclusions saved.')})
api('initial').then(data=>{
 for(const [k,v] of Object.entries(data.config)){if(k==='commercial')$(k).checked=v;else $(k).value=v}
 $('businessInfo').hidden=!$('commercial').checked
 draw(data)
 setInterval(()=>{if(tab==='history'&&historyJobs.some(j=>['Running','Pausing'].includes(j.status)))refresh().catch(fail)},1000)
}).catch(e=>{$('warning').hidden=false;$('warning').textContent='Open the private link from Start.bat. '+e.message})
