import os, sqlite3, json, uuid, hashlib, secrets, hmac
from datetime import datetime,timezone,timedelta
from pathlib import Path
from contextlib import contextmanager
ROOT=Path(__file__).resolve().parents[1]
DATABASE_URL=os.getenv("DATABASE_URL","sqlite:///"+str(ROOT/"data"/"sales.db"))
def now(): return datetime.now(timezone.utc).isoformat()
def future(hours): return (datetime.now(timezone.utc)+timedelta(hours=hours)).isoformat()
def uid(): return str(uuid.uuid4())
def dump(v): return json.dumps(v,ensure_ascii=False,separators=(",",":"),sort_keys=True)
def load(v): return json.loads(v)
def hash_pw(p, salt=None):
    salt=salt or secrets.token_hex(16)
    return salt+":"+hashlib.pbkdf2_hmac("sha256",p.encode(),salt.encode(),310000).hex()
def verify_pw(p,h): return hmac.compare_digest(hash_pw(p,h.split(":")[0]),h)
class DB:
    def __init__(self):
        self.pg=DATABASE_URL.startswith(("postgresql://","postgres://"))
        if self.pg:
            import psycopg
            from psycopg.rows import dict_row
            self.conn=psycopg.connect(DATABASE_URL,row_factory=dict_row)
        else:
            path=DATABASE_URL.removeprefix("sqlite:///")
            Path(path).parent.mkdir(parents=True,exist_ok=True)
            self.conn=sqlite3.connect(path,timeout=10); self.conn.row_factory=sqlite3.Row
            self.conn.execute("PRAGMA foreign_keys=ON")
            self.conn.execute("PRAGMA journal_mode=WAL")
    def execute(self,sql,args=()):
        return self.conn.execute(sql.replace("?","%s") if self.pg else sql,args)
    def all(self,sql,args=()): return [dict(x) for x in self.execute(sql,args).fetchall()]
    def one(self,sql,args=()):
        x=self.execute(sql,args).fetchone(); return dict(x) if x else None
    def insert(self,table,**fields):
        fields.setdefault("id",uid())
        self.execute(f"INSERT INTO {table} ({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})",tuple(fields.values()))
        return fields["id"]
@contextmanager
def db():
    d=DB()
    try:
        yield d; d.conn.commit()
    except BaseException:
        d.conn.rollback(); raise
    finally: d.conn.close()
def migrate():
    with db() as d:
        for s in (ROOT/"migrations"/"001.sql").read_text().split(";"):
            if s.strip(): d.execute(s)
        if d.pg:
            d.execute("CREATE EXTENSION IF NOT EXISTS vector")
            d.execute("ALTER TABLE chunks ADD COLUMN IF NOT EXISTS embedding_vector vector(128)")
            d.execute("CREATE INDEX IF NOT EXISTS chunks_embedding ON chunks USING hnsw (embedding_vector vector_cosine_ops)")
def audit(d,t,actor,entity,action,details=None):
    d.insert("audit_events",tenant_id=t,actor=actor,entity=entity,action=action,timestamp=now(),details=dump(details or {}))
