function workRoleName(role){
 return role==='Менеджер'?'Старший менеджер':role;
}

function workTime(seconds){
 const minutes=Math.floor(seconds/60);
 return Math.floor(minutes/60)+' ч '+minutes%60+' мин';
}

function workSelect(parent,title,options,value){
 const select=receiptField(parent,title,'select');
 for(const [key,text] of options)select.add(new Option(text,key));
 if(value!=null)select.value=value;
 return select;
}

function workChecks(parent,options,selected=[]){
 const checks=options.map(([value,title])=>{
  const label=receiptNode(parent,'label');
  const box=receiptNode(label,'input');
  box.type='checkbox';
  box.checked=selected.includes(value);
  label.append(title);
  return [box,value];
 });
 return ()=>checks.filter(([box])=>box.checked).map(([,value])=>value);
}

function workBox(parent,title,closed=false){
 const box=receiptNode(parent,closed?'details':'div');
 box.className='workbox';
 receiptNode(box,closed?'summary':'h2',title);
 return box;
}

function workTable(parent,head){
 const wrap=receiptNode(parent,'div');
 wrap.className='workscroll';
 const table=receiptNode(wrap,'table');
 const header=receiptNode(table,'tr');
 for(const title of head)receiptNode(header,'th',title);
 return values=>{
  const tr=receiptNode(table,'tr');
  return values.map(value=>receiptNode(tr,'td',String(value)));
 };
}

async function renderWork(id,month='',filter='',target=''){
 const panel=el(id);
 const revision=crypto.randomUUID();
 panel.dataset.version=revision;
 panel.textContent='Загрузка…';
 try{
  const data=await api('work-view',{month});
  if(panel.dataset.version!==revision)return;
  panel.replaceChildren();
  const owner=data.role==='Руководитель';
  const choices=data.objects.map(([key,name,address])=>[key,address?name+' · '+address:name]);
  const codes=Object.entries(data.reasons).map(([code,text])=>[code,code+' · '+text]);
  const reload=()=>renderWork(id,data.month,filter,target);
  async function submit(action,params){
   if(panel.inert)return;
   panel.inert=true;
   try{
    await api(action,{month:data.month,...params});
    await reload();
   }catch(error){alert(error.message)}
   finally{panel.inert=false}
  }
  if(id==='dayPane'){
   const active=data.current;
   const box=workBox(panel,active?'Сейчас · '+active[1]:'Начать рабочий день');
   if(active){
    receiptNode(box,'p',active[3]+' · с '+active[4].slice(0,16)+' МСК');
    if(active[5])receiptNode(box,'p',active[5]+' '+active[6]);
   }
   receiptNode(box,'small','Время фиксируется при нажатии кнопки. Адрес берётся из справочника. GPS не используется.');
   const travel=active?.[1]==='В пути';
   const controls=receiptNode(box,'div');
   const form=receiptNode(box,'div');
   function choose(kind,arrival=false){
    form.replaceChildren();
    const trip=kind==='В пути';
    const dest=trip?workSelect(form,'Куда направляетесь?', ['Объект','Офис','Поставщик','Другое'].map(x=>[x,x])):null;
    const fields=receiptNode(form,'div');
    function build(){
     fields.replaceChildren();
     const destination=dest?.value||kind;
     const params={version:data.version,kind,destination};
     let site,vendor,address,other,comment,vendorNote;
     let reasons=()=>[];
     if(destination==='Объект'){
      site=workSelect(fields,'Объект',[['','Выберите объект'],...choices],arrival?active[2]:'');
      if(!trip){
       receiptNode(fields,'strong','Причины посещения');
       reasons=workChecks(fields,codes);
      }
     }else if(destination==='Поставщик'){
      vendor=receiptField(fields,'Выберите поставщика или введите нового');
      const list=receiptNode(fields,'datalist');
      list.id='routeSuppliers';
      vendor.setAttribute('list',list.id);
      for(const [name] of data.vendors)list.append(new Option(name,name));
      address=receiptField(fields,'Адрес нового поставщика');
      vendorNote=receiptField(fields,'Примечание к поставщику');
      vendor.oninput=()=>{address.value=data.vendors.find(v=>v[0]===vendor.value)?.[1]||''};
      if(arrival){vendor.value=active[3].split(' · ')[0];vendor.oninput()}
     }else if(destination==='Другое')other=receiptField(fields,'Куда направляетесь или что делаете?');
     else if(destination==='Офис'&&data.office)receiptNode(fields,'p',data.office);
     if(!trip&&['Другое','Объект'].includes(kind))comment=receiptField(fields,'Комментарий · обязателен для «Другое»');
     const label=trip?'Выехать':arrival?'Подтвердить прибытие':active?'Перейти к занятию':'Начать рабочий день';
     receiptButton(fields,label,()=>{
      if(site&&!site.value)return alert('Выберите объект.');
      submit('work-mark',{...params,target:Number(site?.value||0),vendor:vendor?.value,address:address?.value,
       vendorNote:vendorNote?.value,place:other?.value,note:comment?.value||other?.value||'',reasons:reasons()});
     }).className='primary';
    }
    if(dest)dest.onchange=build;
    build();
   }
   if(travel)receiptButton(controls,'Я на месте',()=>choose(active[7],true)).className='primary';
   const actions=['В пути','Объект','Офис','Поставщик','Удалённая работа','Другое'];
   if(active)actions.push('Перерыв');
   for(const kind of actions){
    if(active?.[1]===kind&&kind!=='Объект')continue;
    receiptButton(controls,kind==='В пути'?'Выехать':kind,()=>choose(kind));
   }
   if(travel)choose(active[7],true);
   if(active?.[1]==='Объект'){
    receiptButton(box,'Завершить посещение и выбрать следующую точку',()=>{
     choose('В пути');
     form.scrollIntoView({block:'center'});
    }).className='primary';
   }
   if(active)receiptButton(box,'Завершить рабочий день',()=>{
    if(confirm('Завершить текущее занятие и рабочий день?'))submit('work-mark',{kind:'Завершить день',version:data.version});
   });
   receiptNode(box,'small','При смене занятия предыдущая отметка закрывается автоматически.');
   receiptButton(box,'Моя история',()=>showPane('visitsPane'));
   const today=data.rows.filter(r=>r.actor===data.uid&&r.started.startsWith(data.now.slice(0,10)));
   const log=workBox(panel,'Сегодня · '+data.now.slice(0,10));
   if(!today.length)receiptNode(log,'p','Пока нет отметок.');
   for(const r of today)receiptNode(log,'p',r.started.slice(11,16)+' – '+(r.ended?.slice(11,16)||'сейчас')+' · '+r.kind+' · '+r.place+' '+r.reasons);
   return;
  }
  const filters=workBox(panel,'Ведомость посещений');
  const period=receiptField(filters,'Месяц','month',data.month);
  period.onchange=()=>{if(period.value)renderWork(id,period.value,filter,target)};
  const team=new Map((data.team||[]).map(([uid,name,role])=>[uid,name+' · '+workRoleName(role)]));
  for(const r of data.rows)if(!team.has(r.actor))team.set(r.actor,r.person);
  if(owner){
   const person=workSelect(filters,'Сотрудник',[['','Все сотрудники'],...team],filter);
   person.onchange=()=>renderWork(id,data.month,person.value,target);
  }
  const object=workSelect(filters,'Объект',[['','Все объекты'],...choices],target);
  object.onchange=()=>renderWork(id,data.month,filter,object.value);
  const items=data.rows.filter(r=>(!filter||r.actor===Number(filter))&&(!target||r.site===Number(target)));
  const visits=items.filter(r=>r.kind==='Объект'&&r.started.startsWith(data.month));
  const objects=data.objects.filter(r=>(!target||r[0]===Number(target))&&(!filter||!data.team||
   data.team.some(a=>a[0]===Number(filter)&&a[3]===r[0])||visits.some(v=>v.site===r[0])));
  receiptNode(filters,'p','Визитов: '+visits.length+' · Посещено объектов: '+new Set(visits.map(v=>v.site)).size+' из '+objects.length);
  receiptNode(filters,'small',codes.map(c=>c[1]).join('   /   '));
  const days=new Date(...data.month.split('-').map(Number),0).getDate();
  const add=workTable(filters,['Объект','Визиты','План',...Array.from({length:days},(_,i)=>i+1)]);
  for(const [key,name,,plan] of objects){
   const at=visits.filter(r=>r.site===key);
   const cells=add([name,at.length,filter||!owner?'—':plan||'—',...Array(days).fill('')]);
   if(!at.length)cells[1].style.color='#b14a21';
   for(const row of at)receiptButton(cells[Number(row.started.slice(8,10))+2],row.reasons,()=>{
    const detail=el('visit-'+row.id);detail.open=true;detail.scrollIntoView({block:'center'});
   });
  }
  receiptButton(filters,'Скачать Excel за месяц · все доступные записи',async()=>{
   try{
    const bytes=Uint8Array.from(atob(await api('work-export',{month:data.month})),c=>c.charCodeAt(0));
    const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([bytes]));
    a.download='Посещения-'+data.month+'.xlsx';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),3000);
   }catch(e){alert(e.message)}
  });
  const stats=workBox(panel,'Загрузка за месяц');
  const activity=['Объект','В пути','Офис','Поставщик','Удалённая работа','Перерыв','Другое'];
  const addStats=workTable(stats,['Сотрудник','Дней','Визитов','Объектов','Средний визит',...activity,...Object.keys(data.reasons)]);
  for(const [uid,name] of team){
   if(filter&&Number(filter)!==uid)continue;
   const rows=items.filter(r=>r.actor===uid);
   const seen=visits.filter(r=>r.actor===uid);
   const sum=kind=>rows.filter(r=>r.kind===kind).reduce((s,r)=>s+r.seconds,0);
   addStats([name,new Set(rows.map(r=>r.started.slice(0,10))).size,seen.length,new Set(seen.map(r=>r.site)).size,
    seen.length?workTime(sum('Объект')/seen.length):'—',...activity.map(k=>workTime(sum(k))),
    ...Object.keys(data.reasons).map(k=>seen.filter(r=>r.reasons.split(', ').includes(k)).length)]);
   if(owner&&rows.length){
    const money=receiptNode(stats,'details');
    receiptNode(money,'summary',name+' · Стоимость времени');
    const rate=receiptField(money,'Стоимость часа за выбранный месяц, ₽','number',data.rates[uid]??'');
    receiptButton(money,'Сохранить ставку',()=>submit('work-rate',{person:uid,rate:rate.value}));
    if(rate.value){
     const cost=sec=>(sec*Number(data.rates[uid])/3600).toFixed(2)+' ₽';
     receiptNode(money,'p','Дорога по выбранным записям: '+cost(sum('В пути')));
     for(const [key,title] of objects){
      const seconds=rows.filter(r=>r.site===key&&['В пути','Объект'].includes(r.kind)).reduce((s,r)=>s+r.seconds,0);
      if(seconds)receiptNode(money,'p',title+' · на объекте и в пути к нему: '+cost(seconds));
     }
    }
   }
  }
  if(owner){
   const settings=workBox(panel,'Адреса и месячный план посещений',true);
   const all=[[0,'Офис',data.office,0],...data.objects];
   const pick=workSelect(settings,'Место',all);
   const address=receiptField(settings,'Адрес');
   const plan=receiptField(settings,'План визитов всех сотрудников за месяц','number');
   pick.onchange=()=>{
    const row=all.find(r=>r[0]===Number(pick.value));address.value=row[2];plan.value=row[3]||0;plan.disabled=!row[0];
   };
   pick.onchange();
   receiptButton(settings,'Сохранить настройки',()=>submit('work-settings',{target:Number(pick.value),address:address.value,plan:plan.value}));
   for(const [uid,name,role] of new Map(data.team.map(r=>[r[0],r])).values()){
    if(role!=='Менеджер объектов')continue;
    const access=workBox(panel,'Доступ к объектам · '+name,true);
    const selected=workChecks(access,choices,data.team.filter(a=>a[0]===uid).map(a=>a[3]));
    objectSelection(access);
    receiptButton(access,'Обновить доступ',()=>{
     const targets=selected();
     if(confirm(targets.length?'Обновить объекты и завершить текущие сеансы сотрудника?':'Отозвать доступ сотрудника?'))submit('work-access',{person:uid,targets});
    });
   }
  }
  receiptNode(panel,'h2','Маршруты и история отметок');
  const day=receiptField(filters,'Маршрут за конкретный день','date');
  day.min=data.month+'-01';
  day.max=data.month+'-'+days;
  const total=receiptNode(filters,'p');
  day.onchange=()=>{
   const daily=items.filter(r=>!day.value||r.started.startsWith(day.value));
   for(const r of items)el('visit-'+r.id).hidden=!daily.includes(r);
   total.textContent=day.value?activity.map(k=>[k,daily.filter(r=>r.kind===k).reduce((s,r)=>s+r.seconds,0)])
    .filter(([,sec])=>sec).map(([k,sec])=>k+' · '+workTime(sec)).join(' / ')||'Нет завершённых интервалов.':'';
  };
  for(const row of items.reverse()){
   const detail=workBox(panel,row.started.slice(0,16)+' · '+row.person+' · '+row.kind+' · '+row.place,true);
   detail.id='visit-'+row.id;
   receiptNode(detail,'p',row.started+' — '+(row.ended||'сейчас')+' · '+workTime(row.seconds));
   receiptNode(detail,'p',row.reasons+' '+row.note);
   for(const code of ['Р','О']){
    if(!row.reasons.split(', ').includes(code))continue;
    const linked=row.links.filter(v=>v[0]===code).map(v=>v[1]);
    const title=code==='Р'?'Ремонт':'Перемещение';
    receiptNode(detail,'p',title+(linked.length?' · № '+linked.join(', '):' · требуется сверка'));
    for(const [kind,ref,label] of row.options||[]){
     if(kind===code&&!linked.includes(ref))receiptButton(detail,'Связать · '+label,()=>submit('work-link',{entry:row.id,code,ref}));
    }
   }
   for(const [stamp,why,old] of row.edits)receiptNode(detail,'p',stamp+' · '+why+' · Было: '+JSON.parse(old).slice(2).join(' · '));
   if(row.actor===data.uid){
    const edit=receiptNode(detail,'details');
    receiptNode(edit,'summary','Исправить отметку');
    const start=receiptField(edit,'Начало','datetime-local',row.started.replace(' ','T'));
    const end=row.ended?receiptField(edit,'Окончание','datetime-local',row.ended.replace(' ','T')):null;
    const reasons=row.kind==='Объект'?workChecks(edit,codes,row.reasons.split(', ')):()=>[];
    const note=receiptField(edit,'Комментарий','text',row.note);
    const why=receiptField(edit,'Причина исправления');
    receiptButton(edit,'Сохранить исправление',()=>submit('work-edit',{entry:row.id,start:start.value,end:end?.value,reasons:reasons(),note:note.value,why:why.value}));
   }
  }
 }catch(err){panel.textContent=err.message;receiptButton(panel,'Обновить',()=>renderWork(id))}
}
