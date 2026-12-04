const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

class Element {
  constructor(value='') { this.value=value; this.textContent=''; this.children=[]; this.listeners={}; this.hidden=false; }
  addEventListener(name, fn) { this.listeners[name]=fn; }
  setAttribute() {}
  append(child) { this.children.push(child); }
  replaceChildren() { this.children=[]; }
}
const inputs={jobValue:'220',protection:'0',protectionUplift:'15',leadCost:'15',dailyBudget:'30',managementFee:'250',days:'5',jobs:'2',unlimited:'1',rate:'50',perJob:'15',perDay:'0',perWeek:'0',insurance:'0',chemicals:'0',vehicle:'0',perMonth:'0'};
const elements=Object.fromEntries(Object.entries(inputs).map(([key,val])=>[key,new Element(val)]));
for(const id of ['planner-error','planner-results','planner-update','capacity-note','job-price-explanation','month-budget','month-management','month-total-cost','month-leads','month-jobs','month-per-day','month-income','month-expenses','month-left','target-result','target-budget','target-comparison','weekly-management','revenue','ads','expenses','remaining','daily','comparison','planner-graph','month-comparison','month-graph'])elements[id]=new Element();
const document={getElementById:id=>elements[id],createElement:()=>new Element(),createElementNS:()=>new Element()};
const storage={};const localStorage={getItem:k=>storage[k]??null,setItem:(k,v)=>{storage[k]=v;}};
vm.runInNewContext(fs.readFileSync('pedro_workspace/static/profit-planner.js','utf8'),{document,localStorage,Intl,Number,Math,Object,JSON});
const get=id=>elements[id].textContent;
assert.equal(get('month-budget'),'£912');
assert.equal(get('month-leads'),'About 61');
assert.equal(get('month-jobs'),'About 30');
assert.equal(get('month-income'),'£6,688');
assert.equal(get('month-expenses'),'£456');
assert.equal(get('month-management'),'£250');
assert.equal(get('month-total-cost'),'£1,618');
assert.equal(get('month-left'),'£5,070');
assert.match(get('target-budget'),/£1,300 per month/);
assert.match(get('target-budget'),/£388 more per month/);
assert.equal(get('remaining'),'£1,692');
assert.equal(elements['month-comparison'].children.length,9);
assert.equal(elements['target-comparison'].children.length,4);
const values=row=>row.children.map(cell=>cell.textContent);
assert.deepEqual(values(elements['target-comparison'].children[1]),['2 jobs/day, 5 days/week','About 43','£9,533','£1,300','£250','£650','£2,200','£7,333','£43']);
elements.protection.value='1';elements.protection.listeners.input();
assert.equal(get('month-income'),'£7,144');assert.equal(get('month-left'),'£5,526');
assert.equal(get('remaining'),'£1,842');assert.match(get('job-price-explanation'),/£235/);
elements.days.value='1';elements.jobs.value='5';elements.days.listeners.input();
assert.equal(get('month-jobs'),'About 30');assert.match(get('capacity-note'),/No maximum/);
assert.match(get('target-result'),/5 jobs per working day/);assert.equal(elements['planner-error'].hidden,true);
assert.equal(values(elements.comparison.children[6])[4], '£892');
elements.unlimited.value='0';elements.jobs.value='3';elements.unlimited.listeners.change();
assert.equal(get('month-jobs'),'About 13');assert.equal(get('month-income'),'£3,055');
assert.equal(get('month-left'),'£1,698');assert.match(get('capacity-note'),/limited to about 13/);
assert.match(get('planner-update'),/13 jobs per month/);
elements.days.value='5';elements.jobs.value='2';elements.days.listeners.change();
assert.equal(get('month-jobs'),'About 30');
elements.rate.value='20';elements.rate.listeners.input();assert.equal(get('month-jobs'),'About 12');
elements.dailyBudget.value='0';elements.dailyBudget.listeners.input();
assert.equal(get('month-leads'),'About 0');assert.equal(get('month-jobs'),'About 0');
assert.equal(get('month-left'),'-£250');assert.equal(elements['planner-error'].hidden,true);
elements.leadCost.value='0';elements.leadCost.listeners.input();
assert.equal(elements['planner-error'].hidden,false);assert.equal(elements['planner-results'].hidden,true);
console.log('Monthly budget and target forecast tests passed');
