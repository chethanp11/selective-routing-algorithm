/* USD, synthetic expectations, no network. This file powers both the CLI and calculator. */
const base = {
  volume:100000, routine:80, miss:10, releases:1, months:24, growth:0, decline:0,
  input:2000, output:500, small:1.25, medium:5, capable:10, reserve:7.5,
  price:100, retry:2, fallback:1, review:1, reviewCost:2, failed:1, extraReview:0,
  route:.001, hourly:60, buildHours:80, upkeep:310, retest:300, automation:0,
  pairs:1, consistency:99, floor:98, aScore:95, bScore:99, maxSeconds:6
};
const presets={
  Conversation:{}, Analyst:{volume:10000,review:25,aScore:99},
  Scale:{volume:300000}, Cheaper:{price:50}, Releases:{releases:3},
  Automation:{automation:75}, Misclassification:{miss:60},
  'Quality failure':{consistency:96}, 'Extra review':{extraReview:.2}
};
function simulate(params={}){
  const x={...base,...params};
  for(const [k,v] of Object.entries(x)){
    if(!(k in base)||!Number.isFinite(v)||v<0||v>1e9)throw Error('Invalid '+k);
  }
  for(const k of ['routine','miss','retry','fallback','review','failed','extraReview','automation','consistency','floor','aScore','bScore','decline']){
    if(x[k]>100)throw Error('Percentage exceeds 100');
  }
  if(x.growth>200||x.price>1000||x.review+x.extraReview>100||x.months>120||x.volume<1||
    ['months','pairs'].some(k=>!Number.isInteger(x[k])||x[k]<1))throw Error('Check horizon, volume or rates');
  const hard=1-x.routine/100, hidden=hard*x.miss/100, ok=1-x.failed/100;
  const scores=[x.aScore,x.bScore,x.consistency];
  const rows=['A','B','C'].map((id,i)=>{
    const c=i===2, setup=c?x.hourly*x.buildHours:0;
    let total=setup,accepted=0;
    const series=[];
    // One plan/draft cycle per request by default. Each extra cycle repeats the same mix.
    const seconds=(i?3:2)+x.retry/100+(c?3*hidden+.05:0);
    const eligible=ok>0&&scores[i]>=x.floor&&seconds*x.pairs<=x.maxSeconds;
    for(let t=0;t<x.months;t++){
      const volume=x.volume*Math.pow(1+x.growth/100,t/12);
      const units=(x.input+4*x.output)/1e6*x.price/100*Math.pow(1-x.decline/100,t/12);
      const [s,m,l,r]=[x.small,x.medium,x.capable,x.reserve].map(v=>v*units);
      const plan=i?l:m;
      const ledger={
        plan, draft:c?s*(1-hard)+m*hard:m,
        // An approved reserve replaces a complex draft, before dispatch.
        reserveAdjustment:hard*x.fallback/100*(r-m),
        retry:m*x.retry/100, replan:c?hidden*(l+s):0, routing:c?x.route:0
      };
      const variable=Object.values(ledger).reduce((a,b)=>a+b,0)*x.pairs+
        x.reviewCost*(x.review+(c?x.extraReview:0))/100;
      const fixed=[200,300,300+x.upkeep][i]+x.releases*
        ([100,200,200+x.retest][i])*(1-x.automation/100);
      const monthly=volume*variable+fixed;
      total+=monthly;accepted+=volume*ok;
      series.push({volume,ledger,variable,fixed,monthly,total,accepted});
    }
    return {id,eligible,score:scores[i],seconds:seconds*x.pairs,setup,series,total,
      perAccepted:accepted?total/accepted:null,first:series[0]};
  });
  const [,b,c]=rows, unit=b.first.variable-c.first.variable;
  const gap=c.first.fixed-b.first.fixed;
  const curve=c.series.map((p,i)=>b.series[i].total-p.total);
  const pay=curve.findIndex(n=>n>=-1e-7);
  const valid=rows.filter(r=>r.eligible).sort((a,b)=>a.total-b.total);
  return {rows,unit,gap,curve,net:curve.at(-1),payback:pay<0?null:pay+1,
    threshold:unit>0?Math.ceil(gap/unit-1e-7):null,
    winner:valid[0]?.id||'Hold'};
}
if(typeof module!=='undefined'){
  module.exports={simulate,base,presets};
  if(require.main===module){
    const fs=require('node:fs');
    const runs=process.argv[2]?{Custom:JSON.parse(fs.readFileSync(process.argv[2],'utf8'))}:presets;
    const out=Object.entries(runs).map(([name,p])=>({name,...simulate(p)}));
    console.table(out.map(({name,rows,winner,net,payback,threshold})=>({name,
      monthly:rows.map(r=>r.first.monthly.toFixed(2)).join(' / '),winner,
      net:+net.toFixed(2),payback,threshold})));
    fs.writeFileSync('lab/results.json',JSON.stringify(out,null,2)+'\n');
  }
}
