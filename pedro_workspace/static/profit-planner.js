(() => {
  const ids = ['jobValue','protection','protectionUplift','leadCost','dailyBudget','managementFee','days','jobs','unlimited','rate','perJob','perDay','perWeek','insurance','chemicals','vehicle','perMonth'];
  const fields = Object.fromEntries(ids.map(id => [id, document.getElementById(id)]));
  const money = new Intl.NumberFormat('en-GB',{style:'currency',currency:'GBP',minimumFractionDigits:0,maximumFractionDigits:0});
  try { const saved=JSON.parse(localStorage.getItem('appolo-profit-planner-v1') || '{}'); ids.forEach(id => { if (saved[id] !== undefined) { if(id==='rate' && fields[id].options && !Array.from(fields[id].options).some(option=>Number(option.value)===Number(saved[id]))) { const option=document.createElement('option');option.value=saved[id];option.textContent=saved[id]+'%';fields[id].append(option); } fields[id].value=saved[id]; } }); } catch (_) {}
  function update() {
    const v=Object.fromEntries(ids.map(id => [id, fields[id].value === '' ? NaN : Number(fields[id].value)]));
    const invalid=ids.some(id => !Number.isFinite(v[id]) || v[id]<0) || v.leadCost<=0 || ![0,1].includes(v.protection) || ![0,1].includes(v.unlimited) || !Number.isInteger(v.days) || v.days<1 || v.days>7 || !Number.isSafeInteger(v.jobs) || v.jobs<1 || v.rate<1 || v.rate>100;
    document.getElementById('planner-error').hidden=!invalid;
    document.getElementById('planner-results').hidden=invalid;
    if (invalid) return;
    try { localStorage.setItem('appolo-profit-planner-v1', JSON.stringify(v)); } catch (_) {}
    const effectiveJobValue=v.jobValue+v.protection*v.protectionUplift;
    document.getElementById('job-price-explanation').textContent='Forecast value per job: '+money.format(effectiveJobValue)+(v.protection ? ' with the selected protection extra.' : ' without an additional protection amount.');
    const model=(jobs,rate,days=v.days) => { const revenue=jobs*days*effectiveJobValue; const ads=jobs*days*v.leadCost/(rate/100); const expenses=jobs*days*v.perJob+days*v.perDay+v.perWeek+(v.insurance+v.chemicals+v.vehicle+v.perMonth)*12/52; const management=v.managementFee*12/52; return {revenue,ads,expenses,management,left:revenue-ads-expenses-management}; };
    const current=model(v.jobs,v.rate);
    const weeksPerMonth=52/12, budgetPerMonth=v.dailyBudget*30.4;
    const monthly=rate => {
      const leads=budgetPerMonth/v.leadCost, potentialJobs=leads*rate/100;
      const jobs=v.unlimited ? potentialJobs : Math.min(potentialJobs,v.jobs*v.days*weeksPerMonth);
      const revenue=jobs*effectiveJobValue;
      const expenses=jobs*v.perJob+v.days*weeksPerMonth*v.perDay+v.perWeek*weeksPerMonth+v.insurance+v.chemicals+v.vehicle+v.perMonth;
      return {leads,jobs,potentialJobs,revenue,expenses,left:revenue-budgetPerMonth-expenses-v.managementFee};
    };
    const projection=monthly(v.rate), workingDays=v.days*weeksPerMonth;
    const whole=x=>new Intl.NumberFormat('en-GB',{maximumFractionDigits:0}).format(x);
    const oneDecimal=x=>new Intl.NumberFormat('en-GB',{maximumFractionDigits:1}).format(x);
    document.getElementById('month-budget').textContent=money.format(budgetPerMonth);
    document.getElementById('month-management').textContent=money.format(v.managementFee);
    document.getElementById('month-leads').textContent='About '+whole(projection.leads);
    document.getElementById('month-jobs').textContent='About '+whole(projection.jobs);
    document.getElementById('month-per-day').textContent='About '+oneDecimal(projection.jobs/workingDays)+' per working day';
    document.getElementById('month-income').textContent=money.format(projection.revenue);
    document.getElementById('month-expenses').textContent=money.format(projection.expenses);
    document.getElementById('month-total-cost').textContent=money.format(budgetPerMonth+projection.expenses+v.managementFee);
    document.getElementById('month-left').textContent=money.format(projection.left);
    document.getElementById('planner-update').textContent='Updated: about '+whole(projection.jobs)+' jobs per month and '+money.format(projection.left)+' left per month before tax.';
    document.getElementById('capacity-note').textContent=v.unlimited ? 'No maximum number of jobs is applied to this forecast. Check that the estimated jobs per working day are achievable.' : projection.potentialJobs>projection.jobs+0.001 ? 'At the selected strike rate the budget could bring about '+whole(projection.potentialJobs)+' jobs, but the forecast is limited to about '+whole(projection.jobs)+' by the working days and jobs per day selected. The full advertising budget is still included.' : 'The forecast is within the working days and jobs per day selected.';
    const targetJobs=v.jobs*workingDays, targetAds=targetJobs*v.leadCost/(v.rate/100);
    const difference=Math.round((targetAds-budgetPerMonth)*100)/100;
    document.getElementById('target-result').textContent='Your target of '+v.jobs+' job'+(v.jobs===1?'':'s')+' per working day is about '+whole(targetJobs)+' jobs per month. At the selected budget and assumptions, the forecast is about '+whole(projection.jobs)+' jobs'+(v.unlimited?' with no job limit.':' after applying that limit.');
    document.getElementById('target-budget').textContent='Estimated ads needed for that target: '+money.format(targetAds)+' per month (about '+money.format(targetAds/30.4)+' per calendar day). '+(difference>0?'That is '+money.format(difference)+' more per month than the selected budget.':'The selected budget covers that estimate.');
    const targetBody=document.getElementById('target-comparison');targetBody.replaceChildren();
    [[1,5],[2,5],[1,7],[2,7]].forEach(([jobs,days])=>{
      const weekly=model(jobs,v.rate,days), factor=weeksPerMonth, monthlyJobs=jobs*days*factor;
      const revenue=weekly.revenue*factor, ads=weekly.ads*factor, expenses=weekly.expenses*factor, management=v.managementFee;
      const row=document.createElement('tr');[jobs+' job'+(jobs===1?'':'s')+'/day, '+days+' days/week','About '+whole(monthlyJobs),money.format(revenue),money.format(ads),money.format(management),money.format(expenses),money.format(ads+management+expenses),money.format(revenue-ads-management-expenses),money.format(ads/30.4)].forEach(value=>{const cell=document.createElement('td');cell.textContent=value;row.append(cell);});targetBody.append(row);
    });
    for (const key of ['revenue','ads','expenses']) document.getElementById(key).textContent=money.format(current[key]);
    document.getElementById('weekly-management').textContent=money.format(current.management);
    document.getElementById('remaining').textContent=money.format(current.left);
    document.getElementById('daily').textContent='Average per working day: '+money.format(current.revenue/v.days)+' income and '+money.format(current.left/v.days)+' left before tax.';
    const tbody=document.getElementById('comparison'), graph=document.getElementById('planner-graph'); tbody.replaceChildren(); graph.replaceChildren();
    const monthlyBody=document.getElementById('month-comparison'), monthGraph=document.getElementById('month-graph'); monthlyBody.replaceChildren(); monthGraph.replaceChildren();
    const rates=[20,25,30,35,40,45,50,55,60];
    rates.forEach(rate => {
      const tr=document.createElement('tr'); [rate+'%',...([1,2,3].map(j=>money.format(model(j,rate).left))),money.format(model(v.jobs,rate).left),money.format(v.leadCost/(rate/100))].forEach(value=>{const td=document.createElement('td');td.textContent=value;tr.append(td);}); tbody.append(tr);
      const m=monthly(rate), monthRow=document.createElement('tr'); [rate+'%','About '+whole(m.jobs),money.format(m.revenue),money.format(budgetPerMonth),money.format(v.managementFee),money.format(m.expenses),money.format(m.left)].forEach(value=>{const td=document.createElement('td');td.textContent=value;monthRow.append(td);});monthlyBody.append(monthRow);
    });
    const ns='http://www.w3.org/2000/svg', svg=document.createElementNS(ns,'svg');
    svg.setAttribute('viewBox','0 0 700 280');svg.setAttribute('role','img');svg.setAttribute('aria-label','Weekly amount left before tax at each conversion rate for one, two and three jobs per day. Exact values are listed in the table above.');
    const all=rates.flatMap(rate=>[1,2,3].map(j=>model(j,rate).left));
    const min=Math.min(0,Math.floor(Math.min(...all)/100)*100), max=Math.max(100,Math.ceil(Math.max(...all)/100)*100), x=i=>80+i*588/(rates.length-1), y=value=>225-(value-min)/(max-min)*180;
    function element(tag,attrs,text){const node=document.createElementNS(ns,tag);Object.entries(attrs).forEach(([k,val])=>node.setAttribute(k,String(val)));if(text!==undefined)node.textContent=text;svg.append(node);}
    for(let i=0;i<=4;i++){const val=min+(max-min)*i/4, yy=y(val);element('line',{x1:80,y1:yy,x2:668,y2:yy,class:'grid'});element('text',{x:70,y:yy+4,'text-anchor':'end'},money.format(val).replace('.00',''));}
    rates.forEach((rate,i)=>element('text',{x:x(i),y:249,'text-anchor':'middle'},rate+'%'));
    [1,2,3].forEach((j,i)=>element('polyline',{points:rates.map((rate,k)=>`${x(k)},${y(model(j,rate).left)}`).join(' '),class:['line-one','line-two','line-three'][i]}));
    graph.append(svg);
    const monthSvg=document.createElementNS(ns,'svg');
    monthSvg.setAttribute('viewBox','0 0 700 280');monthSvg.setAttribute('role','img');monthSvg.setAttribute('aria-label','Estimated amount left per month at each strike rate for the selected daily advertising budget. Exact amounts are in the table above.');
    const outcomes=rates.map(rate=>monthly(rate).left), monthMin=Math.min(0,Math.floor(Math.min(...outcomes)/100)*100), monthMax=Math.max(100,Math.ceil(Math.max(...outcomes)/100)*100), monthY=value=>225-(value-monthMin)/(monthMax-monthMin)*180;
    function monthElement(tag,attrs,text){const node=document.createElementNS(ns,tag);Object.entries(attrs).forEach(([k,val])=>node.setAttribute(k,String(val)));if(text!==undefined)node.textContent=text;monthSvg.append(node);}
    for(let i=0;i<=4;i++){const val=monthMin+(monthMax-monthMin)*i/4,yy=monthY(val);monthElement('line',{x1:80,y1:yy,x2:668,y2:yy,class:'grid'});monthElement('text',{x:70,y:yy+4,'text-anchor':'end'},money.format(val));}
    rates.forEach((rate,i)=>monthElement('text',{x:x(i),y:249,'text-anchor':'middle'},rate+'%'));
    monthElement('polyline',{points:outcomes.map((value,i)=>`${x(i)},${monthY(value)}`).join(' '),class:'line-one'});
    monthGraph.append(monthSvg);
  }
  ids.forEach(id=>{fields[id].addEventListener('input',update);fields[id].addEventListener('change',update);}); update();
})();
