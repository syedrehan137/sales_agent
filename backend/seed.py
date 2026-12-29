from .core import *
def seed():
    migrate()
    with db() as d:
        t=d.one("SELECT id FROM tenants WHERE name=? ",("ElectroLane",))
        if t:return t["id"]
        t=d.insert("tenants",name="ElectroLane")
        pw=os.getenv("DEMO_PASSWORD","DemoSales!2026")
        for role in ("rep","manager","admin"):d.insert("users",tenant_id=t,email=role+"@electrolane.demo",role=role,password_hash=hash_pw(pw),active=1)
        s=load((ROOT/"seed"/"demo.json").read_text())
        for sku,name,category,features,price,stock in s["products"]:d.insert("products",tenant_id=t,sku=sku,name=name,category=category,features_json=dump(features),unit_price=money(price),currency="INR",stock=stock,updated_at=now(),active=1)
        for title,body in s["policies"].items(): index_doc(d,t,title,body)
        for name,email,facts in [("Asha Demo","asha@example.invalid",{"need":"wireless earbuds","intent":"quote","timeline_days":14,"match":True,"budget_fit":"confirmed"}),("Ravi Demo","ravi@example.invalid",{"need":"speaker","intent":"comparison"})]:
            upsert(d,t,{"name":name,"email":email,"consent":True},facts,None,"seed")
        audit(d,t,"seed",t,"demo_initialized")
        return t
if __name__=="__main__":seed()
