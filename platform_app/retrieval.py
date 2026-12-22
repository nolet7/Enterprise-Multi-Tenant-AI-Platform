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
