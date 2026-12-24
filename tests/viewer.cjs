// Unit-test the rendered report's logic with a tiny in-memory DOM, no browser or dependencies.
// Only use the bundled demo output, as this evaluates the generated viewer JavaScript.
const fs = require("node:fs");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const html = fs.readFileSync(process.argv[2], "utf8").replace(/\r\n?/g, "\n");
const {createHash} = require("node:crypto");
for (const tag of ["style", "script"]) {
  const code = html.split("<"+tag+">")[1].split("</"+tag+">")[0];
  const hash = createHash("sha256").update(code).digest("base64");
  assert.ok(html.includes(tag+"-src 'sha256-"+hash+"'"));
}
class Element {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.style = {}; this.attributes = {};
    this.className = ""; this.content = "";
  }
  get firstChild() {return this.children[0]}
  get textContent(){return this.content+this.children.map(v=>v instanceof Element?v.textContent:String(v)).join("")}
  set textContent(c){this.content=c;this.children=[]}
  append(...args){this.children.push(...args)}
  setAttribute(k,v){this.attributes[k]=String(v)}
  getBoundingClientRect(){return {top:0}}
}
const nodes = {};
for (const match of html.matchAll(/<(\w+)[^>]*\sid="([\w-]+)"/g))nodes[match[2]]=new Element(match[1]);
nodes.payload.textContent=html.split('type="application/json">')[1].split('</script>')[0];
const document={
  getElementById:id=>nodes[id],createElement:tag=>new Element(tag),createElementNS:(_,tag)=>new Element(tag),
  addEventListener:(key,fn)=>{document[key]=fn},
  querySelectorAll:sel=>(sel==='.point'?nodes.chart:nodes.list).children.filter(x=>x.className.split(' ').includes(sel.slice(1)))
};
const script=html.split('<script>')[1].split('</script>')[0];
let copied;
const navigator={clipboard:{writeText:async text=>{copied=text}}};
vm.runInNewContext(script,{document,navigator},{timeout:2000});
(async()=>{
  assert.equal(nodes.headline.textContent,'Regression at #05');
  assert.equal(document.querySelectorAll('.point').length,7);
  assert.equal(document.querySelectorAll('.entry').length,7);
  assert.match(nodes.body.textContent,/-    return stars >= cost/);
  assert.match(nodes.body.textContent,/\+    return stars > cost/);
  nodes.output.onclick();
  assert.match(nodes.body.textContent,/exactly 10 stars/);
  nodes.prev.onclick();
  assert.match(nodes.body.textContent,/3 gate checks passed/);
  document.keydown({key:'ArrowRight',target:nodes.output});
  assert.match(nodes.title.textContent,/#05/);
  nodes.changes.onclick();
  document.querySelectorAll('.point')[6].onclick();
  assert.match(nodes.body.textContent,/hud.py/);
  assert.equal(nodes.next.disabled,true);
  document.querySelectorAll('.entry')[0].onclick();
  assert.match(nodes.body.textContent,/Baseline/);
  assert.equal(nodes.prev.disabled,true);
  await nodes.copy.onclick();
  assert.equal(copied,'undocore recover 4');
  delete navigator.clipboard;
  await nodes.copy.onclick();
  assert.match(nodes.fallback.textContent,/Run undocore recover 4/);
  const data=JSON.parse(nodes.payload.textContent);
  data.runs.unshift({
    id:2,planned:3,regressions:[],command:['@python smoke.py'],pins:[],last_pass:6,
    results:[4,5,6].map(point=>({point,status:'pass',elapsed:0.1,detail:'Checks clean'}))
  });
  nodes.payload.textContent=JSON.stringify(data);
  vm.runInNewContext(script,{document,navigator},{timeout:2000});
  assert.equal(nodes.headline.textContent,'All shown checks passed');
  assert.equal(nodes.copy.title,'undocore recover 6');
  assert.equal(nodes.fallback.hidden,true);
  nodes.output.onclick();
  assert.equal(nodes.body.textContent,'Checks clean');
  nodes.next.onclick();
  assert.match(nodes.body.textContent,/No test result/);
  nodes.runs.value=1;
  nodes.runs.onchange();
  assert.match(nodes.body.textContent,/exactly 10 stars/);
  assert.equal(nodes.copy.title,'undocore recover 4');
  data.runs.shift();
  data.runs[0].regressions=[[2,3],[4,5]];
  data.runs[0].results[2].status='fail';
  nodes.payload.textContent=JSON.stringify(data);
  vm.runInNewContext(script,{document,navigator},{timeout:2000});
  assert.equal(nodes.pairs.hidden,false);
  assert.equal(nodes.headline.textContent,'Regression at #03');
  nodes.runs.value=0;
  nodes.pairs.value=1;
  nodes.pairs.onchange();
  assert.equal(nodes.headline.textContent,'Regression at #05');
  assert.equal(nodes.copy.title,'undocore recover 4');
  data.summary=true;
  nodes.payload.textContent=JSON.stringify(data);
  vm.runInNewContext(script,{document,navigator},{timeout:2000});
  assert.equal(nodes.output.hidden,true);
  assert.equal(nodes.copy.hidden,true);
  data.summary=false;
  data.runs=[];
  nodes.payload.textContent=JSON.stringify(data);
  vm.runInNewContext(script,{document,navigator},{timeout:2000});
  assert.equal(nodes.headline.textContent,'Checkpoint history');
  assert.equal(nodes.copy.hidden,true);
  console.log('Viewer logic OK · chart, list, details, navigation, clipboard fallback, run switching, untested history');
})().catch(error=>{console.error(error);process.exitCode=1});
