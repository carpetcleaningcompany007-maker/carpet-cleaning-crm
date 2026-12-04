(() => {
  const ids = ['jobValue','leadCost','days','jobs','rate','perJob','perDay','perWeek','insurance','chemicals','vehicle','perMonth'];
  const fields = Object.fromEntries(ids.map(id => [id, document.getElementById(id)]));
  const money = new Intl.NumberFormat('en-GB',{style:'currency',currency:'GBP',minimumFractionDigits:0,maximumFractionDigits:0});
  try { const saved=JSON.parse(localStorage.getItem('appolo-profit-planner-v1') || '{}'); ids.forEach(id => { if (saved[id] !== undefined) fields[id].value=saved[id]; }); } catch (_) {}
  function update() {
    const v=Object.fromEntries(ids.map(id => [id, fields[id].value === '' ? NaN : Number(fields[id].value)]));
    const invalid=ids.some(id => !Number.isFinite(v[id]) || v[id]<0) || !Number.isInteger(v.days) || v.days<1 || v.days>7 || !Number.isInteger(v.jobs) || v.jobs<1 || v.jobs>3 || v.rate<1 || v.rate>100;
    document.getElementById('planner-error').hidden=!invalid;
    document.getElementById('planner-results').hidden=invalid;
    if (invalid) return;
    try { localStorage.setItem('appolo-profit-planner-v1', JSON.stringify(v)); } catch (_) {}
    const model=(jobs,rate) => { const revenue=jobs*v.days*v.jobValue; const ads=jobs*v.days*v.leadCost/(rate/100); const expenses=jobs*v.days*v.perJob+v.days*v.perDay+v.perWeek+(v.insurance+v.chemicals+v.vehicle+v.perMonth)*12/52; return {revenue,ads,expenses,left:revenue-ads-expenses}; };
    const current=model(v.jobs,v.rate);
    for (const key of ['revenue','ads','expenses']) document.getElementById(key).textContent=money.format(current[key]);
    document.getElementById('remaining').textContent=money.format(current.left);
    document.getElementById('daily').textContent='Average per working day: '+money.format(current.revenue/v.days)+' income and '+money.format(current.left/v.days)+' left before tax.';
    const tbody=document.getElementById('comparison'), graph=document.getElementById('planner-graph'); tbody.replaceChildren(); graph.replaceChildren();
    const rates=[25,30,35,40,45,50,55,60];
    rates.forEach(rate => {
      const tr=document.createElement('tr'); [rate+'%',...([1,2,3].map(j=>money.format(model(j,rate).left))),money.format(v.leadCost/(rate/100))].forEach(value=>{const td=document.createElement('td');td.textContent=value;tr.append(td);}); tbody.append(tr);
    });
    const ns='http://www.w3.org/2000/svg', svg=document.createElementNS(ns,'svg');
    svg.setAttribute('viewBox','0 0 700 280');svg.setAttribute('role','img');svg.setAttribute('aria-label','Weekly amount left before tax at each conversion rate for one, two and three jobs per day. Exact values are listed in the table above.');
    const all=rates.flatMap(rate=>[1,2,3].map(j=>model(j,rate).left));
    const min=Math.min(0,Math.floor(Math.min(...all)/100)*100), max=Math.max(100,Math.ceil(Math.max(...all)/100)*100), x=i=>80+i*84, y=value=>225-(value-min)/(max-min)*180;
    function element(tag,attrs,text){const node=document.createElementNS(ns,tag);Object.entries(attrs).forEach(([k,val])=>node.setAttribute(k,String(val)));if(text!==undefined)node.textContent=text;svg.append(node);}
    for(let i=0;i<=4;i++){const val=min+(max-min)*i/4, yy=y(val);element('line',{x1:80,y1:yy,x2:668,y2:yy,class:'grid'});element('text',{x:70,y:yy+4,'text-anchor':'end'},money.format(val).replace('.00',''));}
    rates.forEach((rate,i)=>element('text',{x:x(i),y:249,'text-anchor':'middle'},rate+'%'));
    [1,2,3].forEach((j,i)=>element('polyline',{points:rates.map((rate,k)=>`${x(k)},${y(model(j,rate).left)}`).join(' '),class:['line-one','line-two','line-three'][i]}));
    graph.append(svg);
  }
  ids.forEach(id=>fields[id].addEventListener('input',update)); update();
})();
