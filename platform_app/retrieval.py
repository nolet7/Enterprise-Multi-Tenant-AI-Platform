"""Deterministic local lexical retrieval. Documents are untrusted evidence."""
import math
import re
from collections import Counter

def words(text):
    return re.findall(r"[a-z0-9]+", text.lower())

def chunks(text, size=900, overlap=100):
    for start in range(0, len(text), size-overlap):
        yield start, text[start:start+size]
        if start+size >= len(text):
            break

def retrieve(rows, query, limit=4):
    q = Counter(words(query))
    scored = []
    for row in rows:
        for offset, part in chunks(row["body"]):
            counts = Counter(words(part))
            score = sum(min(counts[w], n) for w,n in q.items()) / math.sqrt(max(1,len(words(part))))
            if score:
                scored.append({"document_id": row["id"], "title": row["title"], "offset": offset, "text": part, "score": round(score,5)})
    return sorted(scored, key=lambda c: (-c["score"], c["document_id"], c["offset"]))[:limit]

# Local signed feature hashing is a reproducible, non-semantic embedding fallback.
import hashlib
import json
import httpx

DIMENSIONS = 384

def local_vector(text):
    vector = [0.0] * DIMENSIONS
    for word, count in Counter(words(text)).items():
        h = hashlib.blake2b(word.encode(), digest_size=8).digest()
        index = int.from_bytes(h[:4],"big") % DIMENSIONS
        vector[index] += (1 if h[4] & 1 else -1) * math.log1p(count)
    norm=math.sqrt(sum(x*x for x in vector))
    return [round(x/norm,7) for x in vector] if norm else vector

class Embedder:
    """Optional approved semantic embedding endpoint; local hash features otherwise."""
    def __init__(self, url="", key="", model="hash-384", transport=None):
        self.url=url.rstrip("/")
        self.key=key
        self.model=model if url else "hash-384"
        self.transport=transport

    def encode(self, texts):
        return self.encode_with_usage(texts)[0]

    def encode_with_usage(self, texts):
        if not self.url:
            return [local_vector(t) for t in texts],None
        with httpx.Client(timeout=15, transport=self.transport, trust_env=False, follow_redirects=False) as c:
            r=c.post(self.url+"/embeddings",headers={"Authorization":"Bearer "+self.key},json={"model":self.model,"input":texts,"dimensions":DIMENSIONS})
            r.raise_for_status()
            response=r.json()
            rows=sorted(response["data"], key=lambda d:d["index"])
            vectors=[row["embedding"] for row in rows]
            if len(vectors)!=len(texts) or [row["index"] for row in rows]!=list(range(len(texts))) or any(len(v)!=DIMENSIONS or not all(isinstance(x,(int,float)) and math.isfinite(x) for x in v) for v in vectors):
                raise ValueError("Invalid embedding response")
            tokens=response.get("usage",{}).get("prompt_tokens",response.get("usage",{}).get("total_tokens"))
            return vectors,tokens if type(tokens) is int and tokens>=0 else None

def hybrid_search(con, tenant, app, query, vector, model, postgres=False, limit=4):
    q=Counter(words(query))
    if postgres:
        # Independent bounded ANN and indexed lexical candidate sets. Tenant predicates apply
        # to both; the RLS policy is an additional defense. Do not scan all document bodies.
        encoded=json.dumps(vector)
        con.execute("SET LOCAL hnsw.ef_search = 100")
        rows=con.execute("""SELECT c.doc AS document_id,d.title,c.chunk_offset,c.text,
            1-(c.embedding <=> CAST(? AS vector)) AS similarity
            FROM document_chunks c JOIN documents d ON (d.tenant,d.app,d.id)=(c.tenant,c.app,c.doc)
            WHERE c.tenant=? AND c.app=? AND c.model=?
            ORDER BY c.embedding <=> CAST(? AS vector) LIMIT 100""",
            (encoded,tenant,app,model,encoded)).fetchall()
        terms=" | ".join(list(q)[:40])
        if terms:
            lexical=con.execute("""SELECT c.doc AS document_id,d.title,c.chunk_offset,c.text,
                1-(c.embedding <=> CAST(? AS vector)) AS similarity
                FROM document_chunks c JOIN documents d ON (d.tenant,d.app,d.id)=(c.tenant,c.app,c.doc)
                WHERE c.tenant=? AND c.app=? AND c.model=?
                AND to_tsvector('simple',c.text) @@ to_tsquery('simple',?)
                ORDER BY ts_rank_cd(to_tsvector('simple',c.text),to_tsquery('simple',?)) DESC,
                c.doc,c.chunk_offset LIMIT 100""",(encoded,tenant,app,model,terms,terms)).fetchall()
            rows=list({(r["document_id"],r["chunk_offset"]):r for r in [*rows,*lexical]}.values())

    else:
        rows=[]
        for r in con.execute("""SELECT c.doc AS document_id,d.title,c.chunk_offset,c.text,c.embedding
            FROM document_chunks c JOIN documents d ON d.tenant=c.tenant AND d.app=c.app AND d.id=c.doc
            WHERE c.tenant=? AND c.app=? AND c.model=?""",(tenant,app,model)):
            r=dict(r); v=json.loads(r.pop("embedding"))
            norm=math.sqrt(sum(a*a for a in v)*sum(a*a for a in vector))
            r["similarity"]=sum(a*b for a,b in zip(v,vector))/norm if norm else 0
            rows.append(r)
    results=[]
    for r in rows:
        counts=Counter(words(r["text"]))
        lexical=sum(min(counts[w],n) for w,n in q.items())
        similarity=float(r["similarity"] or 0)
        if not math.isfinite(similarity): similarity=0
        # Reject random feature collisions in local mode; external semantic embeddings may match synonyms.
        if not lexical and (model=="hash-384" or similarity<0.35): continue
        score=0.55*min(1,lexical/max(1,sum(q.values())))+0.45*max(0,similarity)
        results.append({"document_id":r["document_id"],"title":r["title"],"offset":r["chunk_offset"],"text":r["text"],"score":round(score,5)})
    return sorted(results,key=lambda r:(-r["score"],r["document_id"],r["offset"]))[:limit]
