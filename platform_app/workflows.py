"""Bounded LangGraph orchestration: retrieve -> evidence guard -> propose, never approve."""
from typing import TypedDict
from langgraph.graph import StateGraph, START, END

class State(TypedDict, total=False):
    question: str
    ticket_title: str
    answer: str
    sources: list
    approval: dict
    status: str

def build_workflow(retrieve, propose, checkpoint=lambda state:None):
    def gather(state):
        result=retrieve(state["question"])
        update={"answer":result["answer"],"sources":result["sources"]}
        checkpoint(update)
        return update
    def propose_node(state):
        return {"approval":propose(state["ticket_title"]),"status":"pending_approval"}
    def finish(state):
        return {"status":"completed" if state["sources"] else "insufficient_evidence"}
    graph=StateGraph(State)
    graph.add_node("retrieve",gather)
    graph.add_node("propose",propose_node)
    graph.add_node("finish",finish)
    graph.add_conditional_edges(START,lambda s:("propose" if s.get("ticket_title") and s["sources"] else "finish") if "sources" in s else "retrieve",{"retrieve":"retrieve","propose":"propose","finish":"finish"})
    graph.add_conditional_edges("retrieve",lambda s:"propose" if s.get("ticket_title") and s["sources"] else "finish",{"propose":"propose","finish":"finish"})
    graph.add_edge("propose",END)
    graph.add_edge("finish",END)
    return graph.compile()
