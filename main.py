import hashlib
import uuid
import json
from fastapi import FastAPI,Depends,Header,HTTPException,Response
from datetime import datetime,timezone
from pydantic import ConfigDict,BaseModel,Field
from sqlalchemy import Float,String,DateTime,select,create_engine,UniqueConstraint
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session,sessionmaker,Mapped,mapped_column,DeclarativeBase
import os
import jwt
from fastapi.security import HTTPAuthorizationCredentials,HTTPBearer
import time

SECRET=os.environ.get("JWT_SECRET","dev-only-change-me")
ALGORITHM="HS256"
TOKEN_TTL_SECONDS=15*60
AUTO_APPROVAL_AMOUNT=5000
USER={"Riya":{"password":"pw1","role":"engineer"},"Shyam":{"password":"pw2","role":"manager"}}

class Login(BaseModel):
    username:str
    password:str

bearer=HTTPBearer()
def create_token(user:str,role:str):
    now=int(time.time())
    payload={"sub":user,"role":role,"iat":now,"exp":now+TOKEN_TTL_SECONDS}
    return jwt.encode(payload,SECRET,ALGORITHM)

def current_user_details(creds:HTTPAuthorizationCredentials=Depends(bearer)):
    try:
        payload=jwt.decode(creds.credentials,SECRET,algorithms=[ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")    
    return {"username":payload["sub"],"role":payload["role"]}    
def manager_only(user:dict=Depends(current_user_details)):
    if user["role"]!="manager":
        raise HTTPException(status_code=403,detail="Managers only")
    return user
engine=create_engine("sqlite:///./expensedesk.db",connect_args={"check_same_thread":False})
SessionLocal=sessionmaker(bind=engine)

class Base(DeclarativeBase):
    pass

class ReimbursmentRow(Base):
    __tablename__="Reimbursment"
    __table_args__=(UniqueConstraint("idempotency_key","owner"),)
    id:Mapped[str]=mapped_column(String,primary_key=True)
    amount:Mapped[float]=mapped_column(Float)
    desc:Mapped[str]=mapped_column(String)
    category:Mapped[str]=mapped_column(String)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=lambda:datetime.now(timezone.utc))
    status:Mapped[str]=mapped_column(String)
    owner:Mapped[str]=mapped_column(String,index=True)
    idempotency_key:Mapped[str|None]=mapped_column(String,nullable=True,)
    request_hash:Mapped[str|None]=mapped_column(String,nullable=True)

class AuditRow(Base):
    __tablename__="Audit"
    id:Mapped[str]=mapped_column(String,primary_key=True)
    claim_id:Mapped[str]=mapped_column(String,index=True)
    actor:Mapped[str]=mapped_column(String)
    action:Mapped[str]=mapped_column(String)
    old_status:Mapped[str|None]=mapped_column(String,nullable=True)
    new_status:Mapped[str]=mapped_column(String)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=lambda:datetime.now(timezone.utc))
        

Base.metadata.create_all(engine)

class ReimbursmentRequest(BaseModel):
    amount:float=Field(gt=0)
    category:str
    desc:str
class ReimbursmentResponse(BaseModel):
    model_config=ConfigDict(from_attributes=True)
    id:str
    amount:float
    category:str
    desc:str
    status:str
    created_at:datetime
class AuditResponse(BaseModel):
    model_config=ConfigDict(from_attributes=True)
    id:str
    claim_id:str
    actor:str
    action:str
    old_status:str | None
    new_status:str
    created_at:datetime
class IndempotencyConflict(Exception):
    pass
def get_db():
    db=SessionLocal()
    try:
        yield db
    finally:
        db.close()    
def fingerprint(req:ReimbursmentRequest)->str:
    return hashlib.sha256(json.dumps(req.model_dump(),sort_keys=True,default=str).encode("utf-8")).hexdigest()
def find_by_key(db:Session,key:str,own:str)->ReimbursmentRow | None:
    return db.scalar(select(ReimbursmentRow).where(ReimbursmentRow.idempotency_key==key,ReimbursmentRow.owner==own))
def replay(existing:ReimbursmentRow,fp)->ReimbursmentRow:
    if existing.request_hash!=fp:
        raise IndempotencyConflict
    return existing
def log_audit(db:Session,claim_id:str,actor:str,action:str,new_status:str,old_status:str | None=None): 
    arow=AuditRow(id=str(uuid.uuid4()),claim_id=claim_id,actor=actor,action=action,new_status=new_status,old_status=old_status)
    db.add(arow)
    return arow
def create_reimbursment(db:Session,req:ReimbursmentRequest,own:str,key:str | None=None):
    fp=fingerprint(req)
    if key:
        existing=find_by_key(db,key,own)
        if existing:
            return replay(existing,fp),False
    if req.amount<=AUTO_APPROVAL_AMOUNT:
        initial_status="approved"
    else:
        initial_status="pending_approval"        
    row=ReimbursmentRow(id=str(uuid.uuid4()),amount=req.amount,category=req.category,desc=req.desc,status=initial_status,idempotency_key=key,request_hash=fp,owner=own)
    db.add(row)
    log_audit(db,row.id,actor=own,action="created",new_status=initial_status)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing=find_by_key(db,key,own) if key else None
        if existing is None:
            raise
        return replay(existing,fp),False
    db.refresh(row)
    return row,True   


app=FastAPI()
@app.post("/login")
def login(body:Login):
    user=USER.get(body.username)
    if user is None or user["password"]!=body.password:
        raise HTTPException(status_code=401, detail="Invalid username or password")
    return {"access_token":create_token(body.username,user["role"]),"token_type":"bearer"}

@app.post("/reimbursment",response_model=ReimbursmentResponse,status_code=201)
def create(
    response:Response,
    req:ReimbursmentRequest,
    owner:str=Depends(current_user_details),
    idempotency_key:str | None=Header(default=None),
    db:Session=Depends(get_db),
):
    try:
        row,created=create_reimbursment(db,req,own=owner["username"],key=idempotency_key)
    except IndempotencyConflict:
        raise HTTPException(status_code=409,detail="Idempotency-Key was already used with a different body")
    if not created:
        response.status_code=200
    return row    

@app.get("/reimbursment/{id}",response_model=ReimbursmentResponse)
def get_one(id:str, user:dict=Depends(current_user_details),db:Session=Depends(get_db)):
    row=db.scalar(select(ReimbursmentRow).where(ReimbursmentRow.id==id,ReimbursmentRow.owner==user["username"]))
    if row is None:
        raise HTTPException(status_code=404,detail="Not Found")
    return row
@app.get("/reimbursment",response_model=list[ReimbursmentResponse])
def get(user:dict=Depends(current_user_details),db:Session=Depends(get_db)):
    return db.scalars(select(ReimbursmentRow).where(ReimbursmentRow.owner==user["username"]).order_by(ReimbursmentRow.created_at.desc())).all()

@app.post("/reimbursment/{id}/approve",response_model=ReimbursmentResponse)
def approval(id:str,user:dict=Depends(manager_only),db:Session=Depends(get_db)):
    row=db.scalar(select(ReimbursmentRow).where(ReimbursmentRow.id==id))
    if row is None:
        raise HTTPException(status_code=404,detail="Not Found")
    if row.owner==user["username"]:
        raise HTTPException(status_code=403,detail="Cannot approve your own claim")
    if row.status!="pending_approval":
        raise HTTPException(status_code=409,detail="Claim is not pending approval")
    old_status=row.status
    row.status="approved"
    log_audit(db,row.id,actor=user["username"],action="approved",old_status=old_status,new_status="approved")
    db.commit()
    db.refresh(row)
    return row

@app.post("/reimbursment/{id}/reject",response_model=ReimbursmentResponse)
def rejected(id:str,user:dict=Depends(manager_only),db:Session=Depends(get_db)):
    row=db.scalar(select(ReimbursmentRow).where(ReimbursmentRow.id==id))
    if row is None:
        raise HTTPException(status_code=404,detail="Not Found")
    if row.owner==user["username"]:
        raise HTTPException(status_code=403,detail="Cannot reject your own claim")
    if row.status!="pending_approval":
        raise HTTPException(status_code=409,detail="Claim is not pending approval")
    old_status=row.status
    row.status="rejected"
    log_audit(db,claim_id=row.id,actor=user["username"],action="rejected",old_status=old_status,new_status="rejected")
    db.commit()
    db.refresh(row)
    return row
@app.get("/audit/{claim_id}",response_model=list[AuditResponse])
def audit_read(claim_id:str,db:Session=Depends(get_db),user:dict=Depends(manager_only)):
    return db.scalars(select(AuditRow).where(AuditRow.claim_id==claim_id).order_by(AuditRow.created_at)).all()


