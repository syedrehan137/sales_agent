"""Run with real provider settings against the app. No sends or writes beyond chat."""
import os, httpx
base=os.getenv("TEST_BASE_URL","http://127.0.0.1:8000")
r=httpx.post(base+"/v1/chat",json={"message":"Find wireless earbuds under INR 3000, using search_catalog."},timeout=25)
r.raise_for_status();x=r.json()
assert x["provider"]=="openai" and not x["provider_error"],x
assert any(t["tool"]=="search_catalog" and t["ok"] for t in x["tool_trace"]),x
assert x["sources"] and x["products"],x
assert all(float(p["unit_price"])<=3000 and p["stock"]>0 for p in x["products"]),x
print("Live provider smoke passed:", x["trace_id"], x["answer"])
