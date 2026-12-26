const test=require('node:test'), a=require('node:assert/strict');
const {simulate:s,presets:p}=require('./economics.cjs');
test('default ledger',()=>{
 const d=s(); a.equal(d.winner,'C');a.equal(d.payback,12);a.equal(d.threshold,60397);
 a.deepEqual(d.rows.map(r=>Math.round(r.first.monthly)),[6342,8542,8142]);
 a.ok(Math.abs(d.net-4800)<1e-6);a.equal(d.rows[2].perAccepted.toFixed(5),'0.08426')
});
test('threshold',()=>{for(const v of [60396,60397]){
 const [,b,c]=s({volume:v}).rows;a.equal(c.first.monthly<b.first.monthly,v===60397)
}});
test('assisted and stress',()=>a.deepEqual(Object.values(p).map(x=>s(x).winner),[...'CACBBCBBB']));
test('no payback',()=>{a.equal(s({routine:0}).threshold,null);a.equal(s({months:11}).winner,'B');a.equal(s({extraReview:.2}).payback,null)});
test('unknown quality and negative inputs',()=>{a.throws(()=>s({aScore:NaN}));a.throws(()=>s({review:-1}));a.throws(()=>s({months:0}))});
test('no accepted answers',()=>{a.equal(s({failed:100}).winner,'Hold');a.equal(s({failed:100}).rows[0].perAccepted,null)});
test('declining prices and growth',()=>{a.ok(s({growth:10}).net>s().net);a.ok(s({decline:15}).net<s().net)});
test('latency gate',()=>a.equal(s({maxSeconds:1}).winner,'Hold'));
test('fallback accounted once',()=>a.ok(Math.abs(s({fallback:100}).rows[2].first.ledger.reserveAdjustment-.002)<1e-8));
