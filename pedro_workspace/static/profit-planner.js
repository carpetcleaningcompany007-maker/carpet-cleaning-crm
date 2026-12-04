(() => {
  const ids = ['jobValue','leadCost','days','jobs','rate','perJob','perDay','perWeek','insurance','chemicals','vehicle','perMonth'];
  const fields = Object.fromEntries(ids.map(id => [id, document.getElementById(id)]));
  const money = new Intl.NumberFormat('en-GB',{style:'currency',currency:'GBP'});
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
    const rates=[25,30,35,40,45,50,55,60], max=Math.max(1,...rates.map(r=>model(v.jobs,r).left));
    rates.forEach(rate => {
      const tr=document.createElement('tr'); [rate+'%',...([1,2,3].map(j=>money.format(model(j,rate).left))),money.format(v.leadCost/(rate/100))].forEach(value=>{const td=document.createElement('td');td.textContent=value;tr.append(td);}); tbody.append(tr);
      const row=document.createElement('div');row.className='planner-graph-row';const label=document.createElement('span');label.textContent=rate+'%';const track=document.createElement('div');track.className='planner-bar-track';const bar=document.createElement('div');bar.className='planner-bar';bar.style.width=Math.max(0,model(v.jobs,rate).left)/max*100+'%';track.append(bar);const value=document.createElement('span');value.textContent=money.format(model(v.jobs,rate).left);row.append(label,track,value);graph.append(row);
    });
  }
  ids.forEach(id=>fields[id].addEventListener('input',update)); update();
})();
