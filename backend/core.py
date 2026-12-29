import re, math, hashlib
from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime, timezone
from fastapi import HTTPException
from .db import *
def fail(code,msg): raise HTTPException(code,msg)
def scoped(d,table,t,i):
    r=d.one(f"SELECT * FROM {table} WHERE tenant_id=? AND id=?",(t,i))
    if not r: fail(404,"Record not found")
    return r
def staff_lead(d,t,i,user=None):
    r=scoped(d,"leads",t,i)
    if user and user["role"]=="rep" and r["owner_id"]!=user["id"]: fail(403,"Lead is not assigned to you")
    return r
def score(f,consent=False):
    evidence={"need":15 if f.get("need") else 0,"match":10 if f.get("match") else 0,"budget":25 if f.get("budget_fit")=="confirmed" else 10 if f.get("budget_fit")=="flexible" else 0,"timeline":0,"intent":{"quote":20,"demo":20,"comparison":10,"browsing":5}.get(f.get("intent"),0),"consent":10 if consent else 0}
    days=f.get("timeline_days")
    if isinstance(days,int) and days>=0: evidence["timeline"]=20 if days<=30 else 10 if days<=90 else 5
    s=sum(evidence.values())
    return {"score":s,"tier":"hot" if s>=75 else "warm" if s>=45 else "cold","evidence":evidence,"missing_fields":[k for k in ["need","match","budget_fit","timeline_days","intent"] if f.get(k) is None or f.get(k)==""]}
def products(d,t,query="",category=None,budget_max=None,required_features=None,**kw):
    rows=d.all("SELECT * FROM products WHERE tenant_id=? AND active=1 AND stock>0 ORDER BY sku",(t,))
    words=set(re.findall(r"[a-z0-9]+",query.lower()))-{"need","want","a","an","the","show","me","under","for","with","find","looking","wireless","buy","please","products","product","recommend"}
    out=[]
    for p in rows:
        feats=load(p["features_json"]); hay=(p["name"]+" "+p["category"]+" "+" ".join(feats)).lower()
        if category and category.lower() not in p["category"].lower(): continue
        if budget_max is not None and Decimal(p["unit_price"])>Decimal(str(budget_max)): continue
        if not all(x.lower() in hay for x in required_features or []): continue
        matches=sum(w in hay for w in words)
        if words and not matches: continue
        fit=50*(matches/max(len(words),1)) if words else 50
        p["features"]=feats; p.pop("features_json")
        p["match_factors"]={"need":round(fit,2),"budget":30 if budget_max is not None else 0,"availability":20}
        p["rank"]=sum(p["match_factors"].values()); out.append(p)
    return sorted(out,key=lambda p:(-p["rank"],Decimal(p["unit_price"])))[:3]
def tokens(s):
    return [re.sub(r"(?:ed|s)$","",w) if len(w)>4 else w for w in re.findall(r"[a-z0-9]+",s.lower())]
def vector(s):
    v=[0.0]*128
    for w in tokens(s):
        if w in {"the","a","is","it","to","of","and","you","what","how","for","can","i","do","my","your","does","are","on","in","with"}:continue
        v[int(hashlib.sha256(w.encode()).hexdigest(),16)%128]+=1
    n=math.sqrt(sum(x*x for x in v)) or 1
    return [x/n for x in v]
def index_doc(d,t,title,body):
    old=d.one("SELECT MAX(version) AS v FROM knowledge_docs WHERE tenant_id=? AND title=?",(t,title))
    d.execute("UPDATE knowledge_docs SET status='archived' WHERE tenant_id=? AND title=?",(t,title))
    i=d.insert("knowledge_docs",tenant_id=t,title=title,version=(old["v"] or 0)+1,status="active",uploaded_at=now())
    for k in range(0,len(body),800):
        text=body[k:k+800]; v=vector(title+" "+text)
        c=d.insert("chunks",tenant_id=t,doc_id=i,text=text,embedding=dump(v),source_locator=f"characters {k+1}-{k+len(text)}")
        if d.pg: d.execute("UPDATE chunks SET embedding_vector=?::vector WHERE id=?",(dump(v),c))
    return i
def knowledge(d,t,query,top_k=3,product_id=None):
    q=vector(query)
    base="SELECT c.id,c.text,c.embedding,c.source_locator,k.id AS doc_id,k.title,k.version,k.uploaded_at FROM chunks c JOIN knowledge_docs k ON k.id=c.doc_id WHERE c.tenant_id=? AND k.tenant_id=? AND k.status='active'"
    if d.pg: rows=d.all(base+" ORDER BY c.embedding_vector <=> ?::vector LIMIT 50",(t,t,dump(q)))
    else: rows=d.all(base,(t,t))
    query_tokens=set(tokens(query))-{"the","a","is","it","to","of","and","you","what","how","for","can","i","do","my","your","does","are","on","in","with","please","policy"}
    result=[]
    for r in rows:
        if not query_tokens.intersection(tokens(r["title"]+" "+r["text"])): continue
        sim=sum(a*b for a,b in zip(q,load(r.pop("embedding"))))
        if sim>=.12: r["similarity"]=round(sim,3); result.append(r)
    return sorted(result,key=lambda x:-x["similarity"])[:min(top_k,5)]
def money(x): return str(Decimal(x).quantize(Decimal(".01"),rounding=ROUND_HALF_UP))
def calc_quote(d,t,items,currency="INR"):
    if not items: fail(400,"At least one item required")
    amounts=[]; total=Decimal(0); seen=set()
    for it in items:
        i=it["product_id"]; qty=it["qty"]
        if i in seen or not isinstance(qty,int) or qty<1 or qty>100: fail(400,"Invalid or duplicate item")
        seen.add(i); p=scoped(d,"products",t,i)
        if p["currency"]!=currency or not p["active"] or p["stock"]<qty: fail(409,"Product unavailable or currency mismatch")
        subtotal=Decimal(p["unit_price"])*qty; tax=Decimal(money(subtotal*Decimal(".18"))); total+=subtotal+tax
        amounts.append({"product_id":i,"name":p["name"],"qty":qty,"unit_price":money(p["unit_price"]),"tax":money(tax),"discount":"0.00","line_total":money(subtotal+tax),"price_version":p["updated_at"]})
    shipping=Decimal(0) if total>=3000 else Decimal(75)
    return {"items":amounts,"currency":currency,"tax_rate":"18%","shipping":money(shipping),"total":money(total+shipping),"validity":future(48),"pricing_rule":"Demo INR: 18% tax, shipping ₹75 below ₹3000 tax-inclusive; no discounts"}
def task(d,t,l,kind="follow_up",due=None):
    if not l["consent"] or l["stage"] in ("Won","Lost"): fail(409,"Contact consent or active stage required")
    key=l["id"]+":"+kind
    old=d.one("SELECT id FROM tasks WHERE tenant_id=? AND dedupe_key=? AND status IN ('pending','running')",(t,key))
    return old["id"] if old else d.insert("tasks",tenant_id=t,lead_id=l["id"],owner_id=l["owner_id"],type=kind,due_at=due or future(24),status="pending",dedupe_key=key)
def upsert(d,t,contact,facts,session,actor):
    email=(contact.get("email") or "").strip().lower() or None; phone=re.sub(r"[^0-9+]","",contact.get("phone") or "") or None
    if not contact.get("consent") or not (email or phone):fail(400,"Explicit consent and contact are required")
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+",email):fail(400,"Invalid email")
    if phone and not re.fullmatch(r"\+?\d{7,15}",phone):fail(400,"Invalid phone")
    old=d.all("SELECT * FROM leads WHERE tenant_id=? AND (email=? OR phone=?)",(t,email,phone))
    if len(old)>1:fail(409,"Contact matches multiple leads; staff review needed")
    owner=d.one("SELECT id FROM users WHERE tenant_id=? AND role='rep' AND active=1 ORDER BY email",(t,))
    c={"status":"granted","timestamp":now(),"purpose":"sales quote and follow-up","channel":"email" if email else "phone","source":"explicit form consent"}
    if old:
        l=old[0]
        # Public users may not overwrite an existing contact's identity or historical profile.
        if session and not d.one("SELECT id FROM conversations WHERE tenant_id=? AND session_id=? AND lead_id=?",(t,session,l["id"])):
            fail(409,"Existing contact; staff verification required")
        facts={**load(l["qualification_json"]),**facts}; s=score(facts,True)
        d.execute("UPDATE leads SET qualification_json=?,score=?,consent=1,consent_json=?,updated_at=?,version=version+1 WHERE id=? AND tenant_id=?",(dump(facts),s["score"],dump(c),now(),l["id"],t)); i=l["id"]
    else:
        s=score(facts,True); i=d.insert("leads",tenant_id=t,name=contact.get("name") or "Customer",email=email,phone=phone,consent=1,consent_json=dump(c),source="web" if session else "staff",owner_id=owner["id"] if owner else None,stage="Qualified" if facts.get("need") else "New",score=s["score"],qualification_json=dump(facts),created_at=now(),updated_at=now())
    if session:d.execute("UPDATE conversations SET lead_id=? WHERE tenant_id=? AND session_id=?",(i,t,session))
    audit(d,t,actor,i,"lead_upsert",{"score":s["score"]})
    l=scoped(d,"leads",t,i); task(d,t,l)
    return l
def save_quote(d,t,l,items,currency,actor):
    q=calc_quote(d,t,items,currency)
    for old in d.all("SELECT * FROM quotes WHERE tenant_id=? AND lead_id=? AND status='draft' AND validity>?",(t,l["id"],now())):
        snapshot=load(old["snapshot_json"])
        if snapshot["items"]==q["items"] and snapshot["currency"]==currency:return {"id":old["id"],**snapshot}
    i=d.insert("quotes",tenant_id=t,lead_id=l["id"],status="draft",validity=q["validity"],total=q["total"],currency=currency,snapshot_json=dump(q),created_at=now())
    for x in q["items"]:d.insert("quote_items",tenant_id=t,quote_id=i,product_id=x["product_id"],qty=x["qty"],unit_price=x["unit_price"],tax=x["tax"],discount=x["discount"])
    if l["stage"] in ("New","Qualified"):d.execute("UPDATE leads SET stage='Proposal',version=version+1,updated_at=? WHERE tenant_id=? AND id=?",(now(),t,l["id"]))
    audit(d,t,actor,i,"quote_created",{"lead_id":l["id"]});return {"id":i,**q}
def draft(d,t,l,intent="follow-up",body=None,subject=None):
    if not l["consent"] or not l["email"]:fail(409,"Email consent and recipient required")
    q=d.one("SELECT * FROM quotes WHERE tenant_id=? AND lead_id=? ORDER BY created_at DESC LIMIT 1",(t,l["id"]))
    facts=load(l["qualification_json"]); context=facts.get("need","your product enquiry")
    body=body or f"Hi {l['name']},\n\nThank you for your interest in {context}. "+(f"Your draft quote totals {q['currency']} {q['total']} and is valid until {q['validity'][:10]}. " if q else "")+"Please let us know if you have questions or would like to discuss the next step.\n\nElectroLane Sales"
    i=d.insert("drafts",tenant_id=t,lead_id=l["id"],body=body,subject=subject or "Your ElectroLane enquiry",channel="email",version=1,created_at=now())
    return scoped(d,"drafts",t,i)
def approval(d,t,l,kind,payload,reason,actor):
    if kind not in ("send_draft","send_quote","close_stage"):fail(400,"Unsupported approval action")
    if kind in ("send_draft","send_quote"):
        dr=scoped(d,"drafts",t,payload["draft_id"])
        if dr["lead_id"]!=l["id"]:fail(403,"Draft mismatch")
        payload={**payload,"draft_version":dr["version"],"recipient":l["email"]}
        if kind=="send_quote":
            q=scoped(d,"quotes",t,payload["quote_id"])
            if q["lead_id"]!=l["id"]:fail(403,"Quote mismatch")
    elif payload.get("stage") not in ("Won","Lost") or not payload.get("reason"):fail(400,"Closure reason required")
    h=hashlib.sha256(dump(payload).encode()).hexdigest()
    old=d.one("SELECT * FROM approvals WHERE tenant_id=? AND lead_id=? AND payload_hash=? AND status IN ('pending','succeeded')",(t,l["id"],h))
    if old:return old
    i=d.insert("approvals",tenant_id=t,lead_id=l["id"],action_type=kind,payload_json=dump(payload),payload_hash=h,version=1,status="pending",expires_at=future(24),reason=reason,created_at=now())
    audit(d,t,actor,i,"approval_requested"); return scoped(d,"approvals",t,i)
def decide(d,t,i,user,decision,version,reason):
    if user["role"] not in ("manager","admin"):fail(403,"Manager or admin approval required")
    a=scoped(d,"approvals",t,i)
    if a["status"]!="pending" or a["version"]!=version or a["expires_at"]<now():fail(409,"Approval is no longer pending or valid")
    if d.execute("UPDATE approvals SET status=?,approver_id=?,version=version+1 WHERE id=? AND tenant_id=? AND status='pending' AND version=?",("executing" if decision=="approve" else "rejected",user["id"],i,t,version)).rowcount!=1:fail(409,"Approval already decided")
    l=scoped(d,"leads",t,a["lead_id"]); p=load(a["payload_json"])
    if decision=="approve":
        if a["action_type"]=="close_stage":
            d.execute("UPDATE leads SET stage=?,version=version+1,updated_at=? WHERE tenant_id=? AND id=?",(p["stage"],now(),t,l["id"]))
            d.execute("UPDATE tasks SET status='canceled' WHERE tenant_id=? AND lead_id=? AND status='pending'",(t,l["id"]))
        else:
            if not l["consent"] or not l["email"] or l["email"]!=p["recipient"] or l["stage"] in ("Won","Lost"):fail(409,"Consent, recipient or lead status changed")
            dr=scoped(d,"drafts",t,p["draft_id"])
            if d.one("SELECT id FROM delivery_events WHERE tenant_id=? AND draft_id=? AND status='sent'",(t,dr["id"])):fail(409,"Draft already dispatched")
            if dr["version"]!=p["draft_version"]:fail(409,"Draft version changed")
            if a["action_type"]=="send_quote":
                q=scoped(d,"quotes",t,p["quote_id"]); snap=load(q["snapshot_json"])
                if q["validity"]<now() or q["status"]!="draft":fail(409,"Quote expired or already dispatched")
                fresh=calc_quote(d,t,snap["items"],q["currency"])
                if fresh["items"]!=snap["items"] or fresh["total"]!=snap["total"]:fail(409,"Quote price or stock changed")
                d.execute("UPDATE quotes SET status='sent' WHERE tenant_id=? AND id=?",(t,q["id"]))
            # Transactional demo outbox: a real persisted, inspectable delivery event, not external email.
            d.insert("delivery_events",tenant_id=t,draft_id=dr["id"],provider_id="outbox-"+i,idempotency_key=i,status="sent",attempted_at=now())
        d.execute("UPDATE approvals SET status='succeeded' WHERE tenant_id=? AND id=?",(t,i))
    audit(d,t,user["id"],i,"approval_"+decision,{"reason":reason,"lead_id":l["id"]})
    return scoped(d,"approvals",t,i)
