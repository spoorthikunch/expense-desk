import os
import httpx
from mcp.server.fastmcp import FastMCP

mcp=FastMCP("ExpenseDesk")
ERRORS={401:"Authentication issue",403:"Not allowed",404:"Not Found",409:"Conflict",422:"Invalid Input"}
API_URL=os.environ.get("EXPENSEDESK_API_URL","http://127.0.0.1:8000")

def _headers(extra=None):
    token=os.environ.get("EXPENSEDESK_TOKEN")
    if token is None:
        raise RuntimeError("TOKEN IS INVALID")
    headers={"Authorization":f"Bearer {token}"}
    if extra:
        headers.update(extra)
    return headers  
def _request(method,path,*,json=None,headers=None):
    try:
        resp=httpx.request(method,f"{API_URL}{path}",json=json,headers=_headers(headers))
    except httpx.TimeoutException:
        return None,"The service timed out"
    except httpx.TransportError:
        return None,"Could not reach the service."
    if resp.status_code>=400:
        return None,ERRORS.get(resp.status_code,f"Service error({resp.status_code})")
    data=resp.json()
    if isinstance(data,dict):
        data["_replayed"]=resp.status_code==200 and method=="POST"
    return data,None
@mcp.tool()
def list_my_claims() -> dict:
    """List the claims of the current user."""
    data, error = _request("GET", "/reimbursment")
    return {"error": error} if error else {"reimbursment": data}


@mcp.tool()
def get_claim(claim_id: str) -> dict:
    """Get one claim of the current user by its id."""
    data, error = _request("GET", f"/reimbursment/{claim_id}")
    return {"error": error} if error else data

@mcp.tool()
def submit_claim(amount:float, desc:str, category:str, idempotency_key:str)->dict:
    "Submit a new expense claim. Pass one idempotency_key per logical claim (a new uuid4) and reuse the same key if you retry."
    data,error=_request("POST","/reimbursment",json={"amount":amount,"desc":desc,"category":category},headers={"Idempotency-key":idempotency_key})
    return {"error":error} if error else data
@mcp.tool()
def approve_claim(claim_id:str)->dict:
    "Managers-only and human must confirm before its called"
    data,error=_request('POST',f"/reimbursment/{claim_id}/approve")
    return {"error":error} if error else data
if __name__ == "__main__":
    mcp.run()


