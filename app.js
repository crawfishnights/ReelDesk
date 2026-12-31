'use strict';
const $ = id => document.getElementById(id);
const filters = {all:'All',check:'Needs review',future:'Scheduled',draft:'Local',ok:'Posted'};
const labels = {unconfirmed:'Unconfirmed', 'verify-existing':'Verify', held:'On hold', posted:'Posted',
  registered:'Posted', scheduled:'Scheduled', submitted:'Submitted', ready:'Ready', unbound:'No account',
  waiting:'Waiting',armed:'Armed',queued:'Queued locally',sending:'Sending',uncertain:'Verify',
  draft:'Draft',planned:'Planned',changed:'File changed',processing:'Processing',missed:'Missed'};
let records = [], selected, filter='all', editing, busy=false;
const mobile = matchMedia('(max-width:900px)');
function group(r) {
  if(!r.available) return 'check';
  if(['posted','registered'].includes(r.state)) return 'ok';
  if(['scheduled','submitted','armed','queued'].includes(r.state)) return 'future';
  if(['draft','planned','ready','unbound'].includes(r.state)) return 'draft';
  return 'check';
}
const order = ['check','future','draft','ok'];
const nameOf = r => r.account ? '@'+r.account : 'Unassigned';
const clock = secs => Math.floor(secs/60)+':'+String(Math.floor(secs%60)).padStart(2,'0');
const dateText = s => new Date(s).toLocaleDateString('en-US',{month:'short',day:'numeric',year:new Date(s).getFullYear()===new Date().getFullYear()?undefined:'numeric'});
const timeText = s => new Date(s).toLocaleTimeString('en-US',{hour:'numeric',minute:'2-digit'});
const statusOf = r => !r.available?'Missing file':r.provider==='Direct'&&r.state==='planned'?'Reserved':labels[r.state]||r.state;
const make = (tag, text, cls) => {
  const el = document.createElement(tag);
  if(text!=null) el.textContent=text;
  if(cls) el.className=cls;
  return el;
};
function inspect(r, navigate=false) {
  selected=r;
  for(const row of document.querySelectorAll('.row')) row.setAttribute('aria-current',String(row.dataset.key===r?.id));
  $('details').hidden=!r;
  $('empty').hidden=!!r;
  $('duration').textContent=r?clock(r.seconds):'';
  const video=$('player');
  video.pause();
  video.removeAttribute('src');
  video.removeAttribute('poster');
  video.load();
  if(!r) return;
  video.parentElement.hidden=!r.available;
  if(r.available){
    video.muted=true;
    video.poster='still/'+r.id;
    video.src='video/'+r.id;
  }
  $('title').textContent=r.title;
  $('meta').textContent=[nameOf(r),r.provider,r.slot?dateText(r.slot)+' at '+timeText(r.slot):''].filter(Boolean).join(' · ');
  $('caption').textContent=r.caption || 'No caption yet.';
  $('copy').textContent='Copy caption';
  $('copy').disabled=!r.caption;
  $('notice').className=group(r);
  $('notice').replaceChildren(make('b',statusOf(r)),document.createTextNode(!r.available?
    'Restore the original file and refresh.':r.note||'Local plan only. This will not send a post.'));
  $('edit').hidden=!r.editable;
  $('review').hidden=!r.available||!r.engineSlots?.length;
  $('review').textContent=r.provider==='Local'?'Review & schedule':'Review in publisher';
  $('release').hidden=!r.canRelease;
  $('reservedCode').hidden=!r.reviewCode;
  $('reservedCode').open=false;
  $('jobCode').textContent=r.reviewCode||'';
  if(navigate && mobile.matches) {
    document.body.classList.add('preview');
    window.scrollTo(0,0);
    $('inspector').focus({preventScroll:true});
  }
  $('details').classList.remove('show');
  requestAnimationFrame(()=>$('details').classList.add('show'));
}
function draw(prefer=selected?.id) {
  document.querySelector('.queue').scrollTop=0;
  const q=$('query').value.trim().toLowerCase();
  const profile=$('profile').value;
  const base=records.filter(r=>(!profile||profile===nameOf(r)) &&
    [r.title,r.caption,nameOf(r),r.provider,r.id,statusOf(r)].join(' ').toLowerCase().includes(q));
  $('filters').replaceChildren();
  for(const [key,label] of Object.entries(filters)){
    const button=make('button',label);
    button.append(make('small',base.filter(r=>key==='all'||group(r)===key).length));
    button.setAttribute('aria-pressed',String(filter===key));
    button.onclick=()=>{filter=key;draw();$('filters').querySelector('[aria-pressed=true]').focus({preventScroll:true})};
    $('filters').append(button);
  }
  const shown=base.filter(r=>filter==='all'||group(r)===filter);
  $('rows').replaceChildren();
  for(const r of shown) {
    const button=make('button',null,'row');
    button.dataset.key=r.id;
    const summary=make('span',null,'summary');
    const img=make('img');
    img.alt='';img.loading='lazy';
    img.onerror=()=>{img.onerror=null;img.src='mark.svg'};
    img.src=r.available?'still/'+r.id:'mark.svg';
    const title=make('span');
    title.append(make('b',r.title),make('small',nameOf(r)+' · '+r.provider));
    summary.append(img,title);
    const when=make('span',r.slot?dateText(r.slot)+' ':'—','when');
    if(r.slot) when.append(make('small',timeText(r.slot)));
    button.append(summary,when,make('span',statusOf(r),'status '+group(r)));
    button.onclick=()=>inspect(r,true);
    $('rows').append(button);
  }
  if(!shown.length) $('rows').append(make('p',records.length?'No matching Reels. Try another filter.':'Add your first Reel to start a local plan.','nothing'));
  inspect(shown.find(r=>r.id===prefer)||shown[0]);
}
async function refresh(prefer) {
  if(busy) return;
  busy=$('refresh').disabled=true;
  $('alert').hidden=true;
  $('refresh').querySelector('span').textContent='Reading…';
  try{
    const res=await fetch('queue');
    if(!res.ok) throw Error();
    const data=await res.json();
    $('mode').textContent=data.some(r=>r.launchArmed)?'Publisher · Launch armed':
      data.some(r=>r.engineSlots?.length)?'Publisher · Local review':'Local planner';
    records=data.sort((a,b)=>order.indexOf(group(a))-order.indexOf(group(b))||
      (a.slot?Date.parse(a.slot):Infinity)-(b.slot?Date.parse(b.slot):Infinity));
    const prev=$('profile').value;
    $('profile').replaceChildren(new Option('All accounts',''));
    for(const handle of new Set(records.map(nameOf))) $('profile').add(new Option(handle,handle,false,handle===prev));
    draw(prefer);
  }catch{
    $('alert').hidden=false;
    $('alert').textContent='Queue unavailable. Check the local server and source files, then refresh.';
    records=[];draw();
    $('rows').textContent='Check the error above and try Refresh.';
  }finally{
    busy=$('refresh').disabled=false;
    $('refresh').querySelector('span').textContent='Refresh';
  }
}
$('profile').onchange=$('query').oninput=()=>draw();
$('refresh').onclick=()=>refresh();
$('back').onclick=()=>{
  document.body.classList.remove('preview');
  $('player').pause();
  document.querySelector('[aria-current=true]')?.focus();
};
$('copy').onclick=async()=>{
  try{await navigator.clipboard.writeText(selected.caption);$('copy').textContent='Copied'}
  catch{$('copy').textContent='Select text to copy'}
};
const localDate=d=>new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16);
function edit(r){
  $('player').pause();
  editing=r;
  $('draft').reset();
  $('editTitle').textContent=r?'Edit local plan':'Add a Reel';
  $('fileLabel').hidden=!!r;
  $('file').required=!r;
  $('name').value=r?.title||'';
  $('handle').value=r?.account||'';
  $('text').value=r?.caption||'';
  $('slot').value=r?.slot?localDate(new Date(r.slot)):'';
  $('slot').min=localDate(new Date(Date.now()+60000));
  $('slot').oninput();
  $('error').textContent='';
  $('editor').showModal();
}
$('add').onclick=()=>edit(null);
$('edit').onclick=()=>edit(selected);
$('cancel').onclick=()=>$('editor').close();
$('file').onchange=()=>{
  const f=$('file').files[0];
  if(f&&!$('name').value) $('name').value=f.name.replace(/\.mp4$/i,'').slice(0,100);
};
$('slot').oninput=()=>$('save').textContent=$('slot').value?'Save local plan':'Save draft';
$('draft').onsubmit=async e=>{
  e.preventDefault();
  if(busy || $('save').disabled) return;
  const file=$('file').files[0];
  const t=$('slot').value;
  const data={id:editing?.id,revision:editing?.revision,title:$('name').value,caption:$('text').value,
    account:$('handle').value.trim().replace(/^@/,''),slot:t?new Date(t).toISOString():''};
  if(t && localDate(new Date(t))!==t){$('error').textContent='That local time does not exist.';return}
  $('save').disabled=$('cancel').disabled=true;
  $('editor').oncancel=e=>e.preventDefault();
  $('error').textContent='';
  $('save').textContent='Saving…';
  try {
    const encoded=btoa(String.fromCharCode(...new TextEncoder().encode(JSON.stringify(data))));
    const res=await fetch('save',{method:'POST',headers:{'X-Draft':encoded},body:file||new Blob([])});
    const info=await res.json();
    if(!res.ok){$('error').textContent=info.error||'Unable to save this plan.';return}
    $('editor').close();
    filter='draft';$('profile').value='';$('query').value='';
    await refresh(info.id);
    document.querySelector('[aria-current=true]')?.scrollIntoView({block:'nearest'});
  } catch {
    $('error').textContent='Could not confirm the save. Refresh before trying again.';
  } finally {
    $('save').disabled=$('cancel').disabled=false;
    $('editor').oncancel=null;
    $('slot').oninput();
  }
};
let target, report, checking=false;
function resetReview(){
  report=null;
  $('progress').textContent=$('engineError').textContent='';
  $('proof').hidden=$('reserve').hidden=$('reserve').disabled=true;
  $('confirm').checked=$('rehearse').hidden=false;
}
$('review').onclick=()=>{
  target=selected;
  $('player').pause();
  resetReview();
  $('destination').textContent=target.title+' · '+nameOf(target);
  const local=target.provider==='Local';
  $('timeLabel').textContent=local?'Release time · local':'Release time · Chicago';
  $('rehearse').textContent=local?'Check video':'Run rehearsal';
  $('reserve').textContent=local?'Schedule locally':'Reserve locally';
  $('simulationHint').textContent=local?
    'Check the file and time, then lock this video into your local queue. A separate worker is required to post.':
    target.launchArmed?
    'A separate task controls this release. Rehearsing a copy leaves the live schedule unchanged.':
    'Test the video, caption, delivery and voting with a simulated Instagram account. Nothing is sent.';
  const format=new Intl.DateTimeFormat('en-US',{timeZone:local?undefined:'America/Chicago',weekday:'short',
    month:'short',day:'numeric',year:'numeric',hour:'numeric',minute:'2-digit',timeZoneName:'short'});
  $('times').replaceChildren(...target.engineSlots.map(t=>new Option(format.format(new Date(t)),t)));
  $('publisher').showModal();
};
$('times').onchange=resetReview;
$('dismiss').onclick=()=>$('publisher').close();
$('publisher').oncancel=e=>{if(checking)e.preventDefault()};
$('confirm').onchange=()=>$('reserve').disabled=!$('confirm').checked;
$('checkRelease').onsubmit=e=>{e.preventDefault();if(!report) runEngine(false)};
$('reserve').onclick=()=>{if(report&&!report.holds.length&&$('confirm').checked) runEngine(true)};
async function runEngine(reserving){
  if(checking)return;
  checking=$('rehearse').disabled=$('dismiss').disabled=$('times').disabled=$('reserve').disabled=true;
  $('engineError').textContent='';
  $('progress').textContent=reserving?'Checking the release again…':'Running the publisher offline…';
  try{
    const request={id:target.id,slot:$('times').value};
    if(reserving)request.review=report.review;
    const response=await fetch(reserving?'engine/reserve':'engine/rehearse',{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(request)});
    const info=await response.json();
    if(!response.ok){
      resetReview();
      $('engineError').textContent=info.error||'Check the queue and try again.';
      return;
    }
    if(reserving){
      $('publisher').close();
      filter='all';
      $('query').value='';
      await refresh(target.id);
      document.querySelector('[aria-current=true]')?.scrollIntoView({block:'nearest'});
      return;
    }
    if(info.master!==target.hash||info.caption!==target.caption||info.account!==target.account){
      resetReview();
      $('engineError').textContent='The release changed. Close this window and refresh the queue.';
      return;
    }
    report=info;
    $('progress').textContent=target.provider==='Local'?'Video matches the imported file. Time available.':
      'Rehearsal passed · Simulated receipt verified and poll opened.';
    $('reviewCaption').textContent=report.caption;
    $('checks').replaceChildren();
    for(const [title,value] of [['Master',report.master],['Delivery · '+report.bytes.toLocaleString()+' bytes',report.delivery],['Review code',report.review]]){
      $('checks').append(make('dt',title),make('dd',value));
    }
    $('blockers').replaceChildren();
    if(report.holds.length){
      $('blockers').append(make('b',target.launchArmed?'Existing reservation':'Reservations on hold'),...report.holds.map(s=>make('p',s)));
    }
    $('proof').hidden=false;
    $('consent').hidden=$('reserve').hidden=!!target.launchArmed||!!report.holds.length;
    $('rehearse').hidden=true;
  }catch{
    resetReview();
    $('engineError').textContent='Could not confirm the result. Close and refresh before continuing.';
  }finally{
    checking=$('rehearse').disabled=$('dismiss').disabled=$('times').disabled=false;
  }
}
$('release').onclick=async()=>{
  const row=selected;
  if(!row.canRelease||busy||!confirm('Remove this local reservation and keep the video for editing?'))return;
  $('release').disabled=true;
  try{
    const res=await fetch('engine/release',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({id:row.id,slot:row.slot,review:row.reviewCode})});
    if(!res.ok) throw Error();
    filter='all';
    $('query').value='';
    await refresh(row.id);
    if(selected?.id===row.id&&selected.editable)edit(selected);
  }catch{
    $('alert').hidden=false;
    $('alert').textContent='Could not confirm the change. Refresh to check the job.';
  }finally{$('release').disabled=false}
};
$('zone').textContent='Local time';
refresh();
