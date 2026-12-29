import time, threading, secrets, hashlib, re
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, Depends, Header, HTTPException
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ConfigDict
from typing import Literal
from .agent import *
from .seed import seed
DEMO_TENANT=None
limits=defaultdict(deque); lock=threading.Lock()
def rate(request,key,n):
    ip=request.client.host if request.client else "unknown"; k=(ip,key)
    with lock:
        a=limits[k]; now_t=time.monotonic()
        while a and a[0]<now_t-60:a.popleft()
        if len(a)>=n:fail(429,"Too many requests; please wait")
        a.append(now_t)
def tick():
    count=0
    with db() as d:
        rows=d.all("SELECT * FROM tasks WHERE status='pending' AND due_at<=? ORDER BY due_at LIMIT 100",(now(),))
        for r in rows:
            if d.execute("UPDATE tasks SET status='running' WHERE id=? AND status='pending'",(r["id"],)).rowcount!=1:continue
            l=scoped(d,"leads",r["tenant_id"],r["lead_id"])
            if not l["consent"] or l["stage"] in ("Won","Lost"):
                status="canceled"
            elif not l["email"]:status="needs_review"
            else:
                dr=draft(d,r["tenant_id"],l)
                approval(d,r["tenant_id"],l,"send_draft",{"draft_id":dr["id"]},"Scheduled follow-up due","worker"); status="completed"
            d.execute("UPDATE tasks SET status=? WHERE id=?",(status,r["id"]))
            audit(d,r["tenant_id"],"worker",r["id"],"task_"+status);count+=1
    return count
@asynccontextmanager
async def lifespan(app):
    global DEMO_TENANT
    DEMO_TENANT=seed()
    stop=threading.Event()
    def worker():
        while not stop.wait(15):
            try:tick()
            except Exception:print("Worker failed; inspect database health",flush=True)
    if os.getenv("RUN_WORKER","1")=="1":threading.Thread(target=worker,daemon=True).start()
    yield
    stop.set()
app=FastAPI(title="ElectroLane Sales Agent",version="1.0",lifespan=lifespan)
@app.exception_handler(RequestValidationError)
async def validation(req,e):return JSONResponse(status_code=400,content={"detail":"Invalid request","errors":[{"field":".".join(map(str,x["loc"])),"message":x["msg"]} for x in e.errors()]})
@app.exception_handler(Exception)
async def generic(req,e):
    # Do not expose database, credential or provider details
    return JSONResponse(status_code=503,content={"detail":"Service temporarily unavailable. No uncommitted changes were saved."})
def get_session(d,token):
    if not token or len(token)>200:fail(401,"Session required")
    s=d.one("SELECT * FROM sessions WHERE id=? AND expires_at>?",(hashlib.sha256(token.encode()).hexdigest(),now()))
    if not s:fail(401,"Session expired")
    return s
def new_session(d,t,u=None):
    tok=secrets.token_urlsafe(32); h=hashlib.sha256(tok.encode()).hexdigest()
    d.insert("sessions",id=h,tenant_id=t,user_id=u,expires_at=future(12))
    return tok,h
def bearer(authorization:str|None=Header(default=None)):
    if not authorization or not authorization.startswith("Bearer "):fail(401,"Login required")
    return authorization[7:]
def staff(token=Depends(bearer)):
    with db() as d:
        s=get_session(d,token)
        if not s["user_id"]:fail(403,"Staff only")
        u=scoped(d,"users",s["tenant_id"],s["user_id"])
        if not u["active"]:fail(403,"Account inactive")
        u.pop("password_hash");u["session_id"]=s["id"];return u
def admin(u):
    if u["role"]!="admin":fail(403,"Admin only")
def manager(u):
    if u["role"] not in ("manager","admin"):fail(403,"Manager or admin only")
class Model(BaseModel):model_config=ConfigDict(extra="forbid")
class Login(Model):email:str;password:str
class Chat(Model):
    session_id:str|None=None
    message:str=Field(min_length=1,max_length=3000)
    mode:Literal["customer","staff"]="customer"
    lead_id:str|None=None
class Capture(Model):
    session_id:str
    name:str=Field(min_length=1,max_length=100)
    email:str|None=None
    phone:str|None=None
    consent:bool
    need:str=Field(default="",max_length=300)
    budget:float|None=Field(default=None,ge=0)
    timeline_days:int|None=Field(default=None,ge=0,le=3650)
    product_id:str|None=None
    quantity:int=Field(default=1,ge=1,le=100)
    request_quote:bool=False
    handoff:bool=False
class Decision(Model):decision:Literal["approve","reject"];version:int;reason:str=Field(default="",max_length=500)
class Patch(Model):
    version:int
    stage:Literal["New","Qualified","Proposal","Negotiation","Won","Lost"]|None=None
    reason:str=Field(min_length=1,max_length=500)
    owner_id:str|None=None
    score_override:int|None=Field(default=None,ge=0,le=100)
class DraftIn(Model):lead_id:str;body:str|None=Field(default=None,max_length=5000);subject:str|None=Field(default=None,max_length=150)
class DraftEdit(Model):body:str=Field(min_length=1,max_length=5000);subject:str=Field(min_length=1,max_length=150)
class ApprovalIn(Model):lead_id:str;action_type:Literal["send_draft","send_quote","close_stage"];payload:dict;reason:str=Field(min_length=1,max_length=500)
class Doc(Model):title:str=Field(min_length=1,max_length=150);body:str=Field(min_length=1,max_length=30000)
class ProductIn(Model):
    sku:str=Field(min_length=1,max_length=50);name:str=Field(min_length=1,max_length=100);category:str;features:list[str];unit_price:Decimal=Field(ge=0);currency:str="INR";stock:int=Field(ge=0);active:bool=True
@app.get("/v1/health")
def health():
    with db() as d: d.one("SELECT 1 AS ok")
    return {"status":"ok","database":"postgresql" if DATABASE_URL.startswith("postgres") else "sqlite","model_provider":os.getenv("LLM_PROVIDER","mock"),"model_configured":bool(os.getenv("LLM_API_KEY")),"notification_provider":"local outbox (no external email)"}
@app.post("/v1/auth/login")
def login(x:Login,request:Request):
    rate(request,"login",10)
    with db() as d:
        u=d.one("SELECT * FROM users WHERE tenant_id=? AND email=? AND active=1",(DEMO_TENANT,x.email.lower().strip()))
        if not u or not verify_pw(x.password,u["password_hash"]):fail(401,"Invalid credentials")
        tok,h=new_session(d,u["tenant_id"],u["id"]);audit(d,u["tenant_id"],u["id"],u["id"],"login")
        return {"token":tok,"user":{"id":u["id"],"email":u["email"],"role":u["role"]}}
@app.post("/v1/auth/logout")
def logout(token=Depends(bearer)):
    with db() as d:
        s=get_session(d,token);d.execute("UPDATE sessions SET expires_at=? WHERE id=?",(now(),s["id"]))
    return {"ok":True}
@app.get("/v1/products")
def catalog():
    with db() as d:return {"products":d.all("SELECT * FROM products WHERE tenant_id=? AND active=1 ORDER BY sku",(DEMO_TENANT,))}
@app.post("/v1/products")
def save_product(x:ProductIn,u=Depends(staff)):
    admin(u);t=u["tenant_id"]
    with db() as d:
        p=d.one("SELECT * FROM products WHERE tenant_id=? AND sku=?",(t,x.sku))
        vals=(x.name,x.category,dump(x.features),money(x.unit_price),x.currency,x.stock,now(),int(x.active))
        if p:
            d.execute("UPDATE products SET name=?,category=?,features_json=?,unit_price=?,currency=?,stock=?,updated_at=?,active=? WHERE id=? AND tenant_id=?",vals+(p["id"],t));i=p["id"]
        else:i=d.insert("products",tenant_id=t,sku=x.sku,name=x.name,category=x.category,features_json=dump(x.features),unit_price=money(x.unit_price),currency=x.currency,stock=x.stock,updated_at=now(),active=int(x.active))
        audit(d,t,u["id"],i,"product_saved");return scoped(d,"products",t,i)
@app.post("/v1/chat")
def chat(x:Chat,request:Request,authorization:str|None=Header(default=None)):
    rate(request,"chat",30)
    user=staff(authorization[7:] if authorization and authorization.startswith("Bearer ") else "") if x.mode=="staff" else None
    with db() as d:
        if user:
            t=user["tenant_id"]; sid=user["session_id"]; token=None
            if x.lead_id:staff_lead(d,t,x.lead_id,user)
        elif x.session_id:
            s=get_session(d,x.session_id)
            if s["user_id"]:fail(403,"Customer session required")
            t=s["tenant_id"];sid=s["id"];token=x.session_id
        else:t=DEMO_TENANT;token,sid=new_session(d,t)
        if user:
            c=d.one("SELECT * FROM conversations WHERE tenant_id=? AND session_id=? AND channel=? AND (lead_id=? OR (lead_id IS NULL AND ? IS NULL))",(t,sid,x.mode,x.lead_id,x.lead_id))
        else:c=d.one("SELECT * FROM conversations WHERE tenant_id=? AND session_id=? AND channel=?",(t,sid,x.mode))
        if not c:
            i=d.insert("conversations",tenant_id=t,session_id=sid,lead_id=x.lead_id if user else None,channel=x.mode,summary="",created_at=now());c=scoped(d,"conversations",t,i)
        hist=d.all("SELECT role,content FROM messages WHERE conversation_id=? AND tenant_id=? ORDER BY timestamp DESC LIMIT 8",(c["id"],t))[::-1]
        d.insert("messages",tenant_id=t,conversation_id=c["id"],role="user",content=x.message,timestamp=now(),sources_json="[]")
        r=run_agent(d,t,sid,user,x.message,hist,x.lead_id)
        d.insert("messages",tenant_id=t,conversation_id=c["id"],role="assistant",content=r["answer"],timestamp=now(),sources_json=dump(r["sources"]))
        d.execute("UPDATE conversations SET summary=? WHERE id=? AND tenant_id=?",(x.message[:300],c["id"],t))
        audit(d,t,user["id"] if user else "customer",c["id"],"chat_turn",{"trace_id":r["trace_id"],"intent":r["intent"]})
        return {**r,"session_id":token,"conversation_id":c["id"]}
@app.post("/v1/contact")
def capture(x:Capture):
    with db() as d:
        s=get_session(d,x.session_id)
        if s["user_id"]:fail(403,"Customer session required")
        t=s["tenant_id"]
        f={"need":x.need,"timeline_days":x.timeline_days,"intent":"quote" if x.request_quote else "comparison" if x.product_id else "browsing"}
        if x.product_id:
            p=scoped(d,"products",t,x.product_id)
            f["match"]=bool(p["active"] and p["stock"]>=x.quantity and x.need and any(w in (p["category"]+" "+p["name"]).lower() for w in x.need.lower().split()))
            if x.budget is not None and Decimal(p["unit_price"])<=Decimal(str(x.budget)):f["budget_fit"]="confirmed"
        l=upsert(d,t,x.model_dump(),f,s["id"],"customer")
        q=save_quote(d,t,l,[{"product_id":x.product_id,"qty":x.quantity}],"INR","customer") if x.request_quote and x.product_id else None
        if x.handoff:task(d,t,l,"handoff",now())
        return {"lead_id":l["id"],"quote":q,"message":"Contact saved with consent. Staff can review your request."}
@app.post("/v1/contact/opt-out")
def opt_out(session_id:str):
    with db() as d:
        s=get_session(d,session_id)
        c=d.one("SELECT lead_id FROM conversations WHERE session_id=? AND tenant_id=? AND lead_id IS NOT NULL",(s["id"],s["tenant_id"]))
        if not c:fail(404,"No contact linked")
        t=s["tenant_id"];i=c["lead_id"]
        if not scoped(d,"leads",t,i)["consent"]:return {"ok":True}
        d.execute("UPDATE leads SET consent=0,consent_json=?,score=CASE WHEN score>=10 THEN score-10 ELSE 0 END,version=version+1,updated_at=? WHERE tenant_id=? AND id=?",(dump({"status":"revoked","timestamp":now()}),now(),t,i))
        d.execute("UPDATE tasks SET status='canceled' WHERE tenant_id=? AND lead_id=? AND status='pending'",(t,i));d.execute("UPDATE approvals SET status='canceled' WHERE tenant_id=? AND lead_id=? AND status='pending'",(t,i));audit(d,t,"customer",i,"opt_out")
        return {"ok":True}
def lead_scope(u):return (" AND owner_id=?", (u["id"],)) if u["role"]=="rep" else ("",())
@app.get("/v1/leads")
def leads(stage:str|None=None,owner:str|None=None,tier:str|None=None,cursor:str="",u=Depends(staff)):
    extra,args=lead_scope(u);sql="SELECT * FROM leads WHERE tenant_id=? AND id>?"+extra; params=(u["tenant_id"],cursor)+args
    for field,val in [("stage",stage),("owner_id",owner)]:
        if val:sql+=f" AND {field}=?";params+=(val,)
    if tier in ("hot","warm","cold"):sql+=" AND "+{"hot":"score>=75","warm":"score>=45 AND score<75","cold":"score<45"}[tier]
    with db() as d:
        rows=d.all(sql+" ORDER BY id LIMIT 51",params)
        return {"leads":rows[:50],"next_cursor":rows[49]["id"] if len(rows)>50 else None}
@app.get("/v1/leads/{i}")
def lead_detail(i:str,u=Depends(staff)):
    t=u["tenant_id"]
    with db() as d:
        l=staff_lead(d,t,i,u);return {"lead":l,"qualification":score(load(l["qualification_json"]),bool(l["consent"])),"messages":d.all("SELECT m.* FROM messages m JOIN conversations c ON c.id=m.conversation_id WHERE c.tenant_id=? AND c.lead_id=? ORDER BY m.timestamp",(t,i)),**{k:d.all(f"SELECT * FROM {k} WHERE tenant_id=? AND lead_id=?",(t,i)) for k in ("quotes","tasks","drafts","approvals")}}
@app.patch("/v1/leads/{i}")
def patch(i:str,x:Patch,u=Depends(staff)):
    t=u["tenant_id"]
    with db() as d:
        l=staff_lead(d,t,i,u)
        if l["version"]!=x.version:fail(409,"Lead changed; refresh")
        if x.stage in ("Won","Lost"):return approval(d,t,l,"close_stage",{"stage":x.stage,"reason":x.reason},x.reason,u["id"])
        transitions={"New":["Qualified"],"Qualified":["Proposal"],"Proposal":["Negotiation"],"Negotiation":["Proposal"],"Won":["New"],"Lost":["New"]}
        if x.stage and x.stage!=l["stage"] and x.stage not in transitions[l["stage"]]:fail(409,"Invalid stage transition")
        if l["stage"] in ("Won","Lost") and x.stage:manager(u)
        if x.stage=="Qualified" and not load(l["qualification_json"]).get("need"):fail(409,"Need must be recorded")
        if x.owner_id:manager(u);scoped(d,"users",t,x.owner_id)
        if x.score_override is not None:manager(u)
        d.execute("UPDATE leads SET stage=?,owner_id=?,score=?,version=version+1,updated_at=? WHERE tenant_id=? AND id=? AND version=?",(x.stage or l["stage"],x.owner_id or l["owner_id"],x.score_override if x.score_override is not None else l["score"],now(),t,i,x.version))
        audit(d,t,u["id"],i,"lead_changed",{"reason":x.reason,"old_stage":l["stage"],"new_stage":x.stage,"score_override":x.score_override});return scoped(d,"leads",t,i)
@app.post("/v1/quotes")
def quote(x:Quote,u=Depends(staff)):
    with db() as d:
        l=staff_lead(d,u["tenant_id"],x.lead_id,u);return save_quote(d,u["tenant_id"],l,[a.model_dump() for a in x.line_items],x.currency,u["id"])
@app.post("/v1/drafts")
def create_draft(x:DraftIn,u=Depends(staff)):
    with db() as d:
        l=staff_lead(d,u["tenant_id"],x.lead_id,u);return draft(d,u["tenant_id"],l,body=x.body,subject=x.subject)
@app.post("/v1/drafts/{i}/edit")
def edit_draft(i:str,x:DraftEdit,u=Depends(staff)):
    t=u["tenant_id"]
    with db() as d:
        old=scoped(d,"drafts",t,i);staff_lead(d,t,old["lead_id"],u)
        # Preserve reviewed versions as independent immutable records; supersede pending approval.
        nid=d.insert("drafts",tenant_id=t,lead_id=old["lead_id"],subject=x.subject,body=x.body,channel=old["channel"],version=old["version"]+1,created_at=now())
        for a in d.all("SELECT * FROM approvals WHERE tenant_id=? AND lead_id=? AND status='pending'",(t,old["lead_id"])):
            if load(a["payload_json"]).get("draft_id")==i:d.execute("UPDATE approvals SET status='canceled' WHERE id=?",(a["id"],))
        audit(d,t,u["id"],nid,"draft_version_created",{"previous":i});return scoped(d,"drafts",t,nid)
@app.post("/v1/approvals")
def request_approval(x:ApprovalIn,u=Depends(staff)):
    with db() as d:return approval(d,u["tenant_id"],staff_lead(d,u["tenant_id"],x.lead_id,u),x.action_type,x.payload,x.reason,u["id"])
@app.get("/v1/approvals")
def approvals(status:str|None=None,cursor:str="",u=Depends(staff)):
    t=u["tenant_id"];sql="SELECT a.* FROM approvals a JOIN leads l ON l.id=a.lead_id WHERE a.tenant_id=? AND a.id>?";args=(t,cursor)
    if status:sql+=" AND a.status=?";args+=(status,)
    if u["role"]=="rep":sql+=" AND l.owner_id=?";args+=(u["id"],)
    with db() as d:
        rows=d.all(sql+" ORDER BY a.id LIMIT 51",args)
        for a in rows:
            p=load(a["payload_json"])
            if p.get("draft_id"):a["draft"]=scoped(d,"drafts",t,p["draft_id"])
        return {"approvals":rows[:50],"next_cursor":rows[49]["id"] if len(rows)>50 else None}
@app.post("/v1/approvals/{i}/decision")
def decision(i:str,x:Decision,u=Depends(staff)):
    with db() as d:return decide(d,u["tenant_id"],i,u,x.decision,x.version,x.reason)
@app.get("/v1/tasks")
def tasks(u=Depends(staff)):
    with db() as d:
        extra,args=lead_scope(u);return d.all("SELECT * FROM tasks WHERE tenant_id=?"+extra+" ORDER BY due_at",(u["tenant_id"],)+args)
@app.post("/v1/tasks")
def make_task(x:Task,u=Depends(staff)):
    with db() as d:
        l=staff_lead(d,u["tenant_id"],x.lead_id,u)
        due=x.due_at
        if due:
            try:dt=datetime.fromisoformat(due);assert dt.tzinfo;due=dt.astimezone(timezone.utc).isoformat()
            except Exception:fail(400,"Timezone-aware timestamp required")
        return {"id":task(d,u["tenant_id"],l,x.type,due)}
@app.post("/v1/tasks/run")
def run_tasks(u=Depends(staff)):
    manager(u)
    # Global worker is a deployment process, not a user operation. Tenant-only manual execution below.
    with db() as d:
        t=u["tenant_id"];count=0
        for r in d.all("SELECT * FROM tasks WHERE tenant_id=? AND status='pending' AND due_at<=?",(t,now())):
            if d.execute("UPDATE tasks SET status='running' WHERE id=? AND status='pending'",(r["id"],)).rowcount!=1:continue
            l=scoped(d,"leads",t,r["lead_id"]);status="canceled"
            if l["consent"] and l["stage"] not in ("Won","Lost"):
                status="needs_review"
                if l["email"]:
                    dr=draft(d,t,l);approval(d,t,l,"send_draft",{"draft_id":dr["id"]},"Due follow-up",u["id"]);status="completed"
            d.execute("UPDATE tasks SET status=? WHERE id=?",(status,r["id"]));audit(d,t,u["id"],r["id"],"task_"+status);count+=1
        return {"processed":count}
@app.get("/v1/dashboard")
def dashboard(u=Depends(staff)):
    t=u["tenant_id"];extra,args=lead_scope(u)
    with db() as d:
        ls=d.all("SELECT * FROM leads WHERE tenant_id=?"+extra,(t,)+args);ts=d.all("SELECT * FROM tasks WHERE tenant_id=?"+extra,(t,)+args)
        stages={s:sum(l["stage"]==s for l in ls) for s in ("New","Qualified","Proposal","Negotiation","Won","Lost")}
        closed=stages["Won"]+stages["Lost"]
        return {"total_leads":len(ls),"hot":sum(l["score"]>=75 for l in ls),"pending_tasks":sum(x["status"]=="pending" for x in ts),"overdue":sum(x["status"]=="pending" and x["due_at"]<now() for x in ts),"stages":stages,"conversion":round(stages["Won"]/closed*100,1) if closed else None,"prioritized":sorted(ls,key=lambda z:-z["score"])[:5]}
@app.get("/v1/knowledge")
def docs(u=Depends(staff)):
    with db() as d:return d.all("SELECT * FROM knowledge_docs WHERE tenant_id=? ORDER BY uploaded_at DESC",(u["tenant_id"],))
@app.post("/v1/knowledge")
def add_doc(x:Doc,u=Depends(staff)):
    admin(u)
    with db() as d:
        i=index_doc(d,u["tenant_id"],x.title,x.body);audit(d,u["tenant_id"],u["id"],i,"knowledge_indexed");return {"id":i}
@app.get("/v1/audit")
def audits(u=Depends(staff)):
    manager(u)
    with db() as d:return d.all("SELECT * FROM audit_events WHERE tenant_id=? ORDER BY timestamp DESC LIMIT 200",(u["tenant_id"],))
@app.get("/v1/outbox")
def outbox(u=Depends(staff)):
    manager(u)
    with db() as d:return d.all("SELECT e.*,d.subject,d.body,l.email FROM delivery_events e JOIN drafts d ON e.draft_id=d.id JOIN leads l ON l.id=d.lead_id WHERE e.tenant_id=? ORDER BY attempted_at DESC",(u["tenant_id"],))
@app.get("/v1/users")
def users(u=Depends(staff)):
    manager(u)
    with db() as d:return d.all("SELECT id,email,role,active FROM users WHERE tenant_id=?",(u["tenant_id"],))
@app.get("/v1/export/{i}")
def export(i:str,u=Depends(staff)):
    manager(u);return lead_detail(i,u)
@app.delete("/v1/leads/{i}")
def delete(i:str,u=Depends(staff)):
    admin(u)
    with db() as d:
        t=u["tenant_id"];scoped(d,"leads",t,i)
        d.execute("DELETE FROM conversations WHERE tenant_id=? AND lead_id=?",(t,i))
        d.execute("DELETE FROM leads WHERE tenant_id=? AND id=?",(t,i));audit(d,t,u["id"],i,"subject_deleted");return {"ok":True}
app.mount("/",StaticFiles(directory=ROOT/"frontend",html=True),name="frontend")
