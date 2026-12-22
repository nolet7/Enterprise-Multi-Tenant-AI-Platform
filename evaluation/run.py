"""Deterministic retrieval smoke evaluation; not a general model benchmark."""
import json
from pathlib import Path
from platform_app.retrieval import retrieve

def main():
    d=json.loads(Path(__file__).with_name("dataset.json").read_text())
    hits=0
    for q in d["queries"]:
        result=retrieve(d["documents"],q["question"],limit=1)
        actual=result[0]["document_id"] if result else None
        hits+=actual==q["expected"]
        print(json.dumps({"query":q["question"],"expected":q["expected"],"actual":actual,"pass":actual==q["expected"]}))
    print(json.dumps({"correct":hits,"total":len(d["queries"]),"accuracy":hits/len(d["queries"])}))
    if hits!=len(d["queries"]): raise SystemExit(1)
if __name__=="__main__": main()
