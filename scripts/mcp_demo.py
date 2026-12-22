"""Protocol-level smoke test of the stdio MCP server against a running local API."""
import asyncio
import os
import sys
import uuid
import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    root=os.getenv("PLATFORM_URL","http://127.0.0.1:8000")
    boot=os.environ["BOOTSTRAP_TOKEN"]
    with httpx.Client(base_url=root,timeout=20,trust_env=False) as c:
        def post(path,token,body):
            r=c.post(path,headers={"Authorization":"Bearer "+token},json=body);r.raise_for_status();return r.json()
        admin=post("/v1/tenants",boot,{"name":"MCP smoke"})["token"]
        dev=post("/v1/identities",admin,{"role":"developer"})["token"]
        aid=post("/v1/apps",dev,{"name":"MCP demo"})["id"]
        post("/v1/apps/"+aid+"/documents",dev,{"title":"Office policy","text":"Parking is free for registered vehicles."})
        params=StdioServerParameters(command=sys.executable,args=["-m","platform_app.mcp_server"],env={"PLATFORM_URL":root,"PLATFORM_TOKEN":dev,"PLATFORM_APP_ID":aid})
        async with stdio_client(params) as (read,write):
            async with ClientSession(read,write) as session:
                await session.initialize()
                names={tool.name for tool in (await session.list_tools()).tools}
                assert names=={"search_knowledge","propose_ticket"},names
                result=await session.call_tool("search_knowledge",{"question":"parking"})
                assert not result.isError and "registered vehicles" in str(result),result
                proposal=await session.call_tool("propose_ticket",{"title":"Synthetic MCP investigation","idempotency_key":uuid.uuid4().hex})
                assert not proposal.isError and "pending" in str(proposal),proposal
        print("MCP initialize, tool discovery, authorized retrieval and pending ticket proposal passed; no approval tool exposed.")
if __name__=="__main__": asyncio.run(main())
