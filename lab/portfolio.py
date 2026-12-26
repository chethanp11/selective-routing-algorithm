"""Offline case replay. The planner is a rule-based fixture, not a model."""
import json
from pathlib import Path
from router import route_request
from routing_plan import evaluation_plan

ROOT = Path(__file__).parent
PRICES = {"Small": 1.25, "Medium": 5, "Capable": 10, "Reserve": 7.5}
ROUTES = {"plan": ["Capable"], "draft": ["Small", "Medium"], "check": ["Medium"]}
# Only plan and draft are charged in the cost scenario. Check below is a
# separate, optional QA agent used to demonstrate release impact.
def choose(task, level, unavailable=()):
    models = []
    for name, price in PRICES.items():
        models.append(dict(id=name, provider="fictional", enabled=name not in unavailable,
            input_price_per_1m=price, output_price_per_1m=4*price,
            estimated_latency_ms=1000, context_limit=16000, max_output_tokens=2000,
            capabilities=["reasoning"], quality={task:dict(
                score={"Small":.76,"Medium":.84,"Reserve":.84,"Capable":.94}[name], margin=.03)}))
    return route_request(models, dict(task=task, complexity=level, input_tokens=2000, output_tokens=500),
                         dict(task_routes=ROUTES, task_fallbacks={"draft":"Reserve"}))["selected"]

def replay(case):
    if case not in ("summary","variance","hidden","offline","exhausted","missing"):
        raise ValueError(case)
    log = []
    def call(task, level, down=()):
        selected = choose(task,level,down)
        if not selected:
            log.append(["Hold","No qualified model",0])
            return False
        log.append([task,selected["model_id"],selected["estimated_cost"]])
        return True
    call("plan","high")
    # Approved synthetic extracts. Quarter-end stock versus quarterly flow.
    data = {"arrears_pct":[3.2,2.8], "loss_usd":[100000,120000],
            "older_cohorts":[60000,85000], "other":[40000,35000]}
    if case=="missing":
        data.pop("other")
    answer = "Arrears fell from 3.2% to 2.8%. Losses rose by $20,000."
    evidence = case!="summary"
    if case in ("hidden","summary"):
        call("draft","low")
        if evidence:
            log.append(["Check","Draft lacks cohort attribution",0])
            call("plan","high")
    if evidence:
        if "other" not in data or any(data["older_cohorts"][i]+data["other"][i]!=v
                                     for i,v in enumerate(data["loss_usd"])):
            return dict(case=case, events=log+[["Hold","Unreconciled data",0]],accepted=False)
        delta=lambda key: data[key][1]-data[key][0]
        log.append(["Tool","Reconcile cohort movements",0])
        down={"offline":["Medium"],"exhausted":["Medium","Reserve"]}.get(case,[])
        if not call("draft","medium",down):
            return dict(case=case,events=log,accepted=False)
        answer+=f' Older cohorts contributed +${delta("older_cohorts"):,} and others −${-delta("other"):,}. Cause remains unproven.'
    return dict(case=case,events=log,accepted=True,answer=answer)

def impact(change, cases=100, minutes=.5, hourly=60):
    """Work estimates for a separate optional QA configuration."""
    old={**ROUTES,"draft":["Medium"]} if change=="new" else ROUTES
    reserve={"draft":"Reserve"}
    options={"prompt":dict(changed_tasks=["plan","draft"]),
             "upgrade":dict(changed_models=["Medium"]), "new":{},
             "policy":dict(ranking_changed=True),"fallback":dict(task_fallbacks=reserve),
             "dependency":{}}
    if change not in options or minutes<0 or hourly<0:
        raise ValueError("Invalid scenario or rate")
    plan=evaluation_plan(ROUTES,previous_routes=old,cases_per_pair=cases,**options[change])
    graph={"plan":["draft"],"draft":["check"],"check":["release"],"release":[]}
    impacted=set(plan["workflow_review_tasks"])
    if change=="dependency":
        impacted.add("check")
    pending=list(impacted)
    while pending:
        for child in graph[pending.pop()]:
            if child not in impacted:
                impacted.add(child)
                pending.append(child)
    plan["workflow_scope"]=[k for k in graph if k in impacted]
    # Two cases per affected stage, plus three route boundaries per routed task.
    plan["integration_runs"]=2*len(impacted)+3*len(plan["routing_replay_tasks"])
    plan["effort_hours"]=(plan["integration_runs"]+plan["component_runs"])*minutes/60
    plan["labour_usd"]=round(hourly*plan["effort_hours"],2)
    return plan

if __name__=="__main__":
    out=dict(replays=[replay(c) for c in ("summary","variance","hidden","offline","exhausted","missing")],
             releases={c:impact(c) for c in ("prompt","upgrade","new","policy","fallback","dependency")})
    (ROOT/"traces.json").write_text(json.dumps(out,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
    for entry in out["replays"]:
        print(entry["case"],entry["accepted"],entry["events"])
    for key,value in out["releases"].items():
        print(key,value["component_runs"],value["workflow_scope"],value["labour_usd"])
