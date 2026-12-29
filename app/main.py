import os
import datetime as dt
import re
import time
import json
import hmac
import threading
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qsl
from xml.etree import ElementTree as ET

from fastapi import FastAPI, HTTPException, Request, UploadFile, File
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints
from typing import Annotated
from zoneinfo import ZoneInfo
from .db import DB
from .security import uid, digest, hash_password, verify_password, create_session, authenticate
from .providers import env, oga_configured, transcribe, speak, verify_twilio
from .dialog import start_state, respond, is_farewell
from .imports import extract_document
from .catalog import parse_catalog, all_products, overwrite, order_rows, export_orders

STATIC=Path(__file__).parent/"static"
E164=re.compile(r"^\+[1-9]\d{6,14}$")
class Credentials(BaseModel):
    email:str=Field(min_length=3,max_length=254)
    password:str=Field(min_length=12,max_length=128)
class Registration(Credentials):
    name:str=Field(min_length=2,max_length=100)
    signup_token:str=Field(default="",max_length=256)
class FAQ(BaseModel):
    question:str=Field(min_length=2,max_length=200)
    answer:str=Field(min_length=1,max_length=1500)
DialogText=Annotated[str,StringConstraints(strip_whitespace=True,min_length=5,max_length=400)]
class DialogTexts(BaseModel):
    greeting:DialogText
    note_prompt:DialogText
    farewell:DialogText
class Settings(BaseModel):
    name:Annotated[str,StringConstraints(strip_whitespace=True,min_length=2,max_length=100)]
    minimum_order_cents:int=Field(default=0,ge=0,le=999999999,strict=True)
    shipping_fee_cents:int=Field(default=0,ge=0,le=999999999,strict=True)
    free_shipping_from_cents:int|None=Field(default=None,ge=0,le=999999999,strict=True)
    delivery_info:str=Field(default="",max_length=400)
class OrderStatus(BaseModel):
    status:str=Field(pattern="^(received|processing|shipped|cancelled)$")
class DocumentText(BaseModel):
    name:str=Field(min_length=1,max_length=150)
    text:str=Field(min_length=1,max_length=50000)
class Message(BaseModel):
    message:str=Field(min_length=1,max_length=2000)

def create_app(database=None):
    db=DB(database)
    cloud=env("APP_ENV","local")=="cloud"
    provider=env("PHONE_PROVIDER","demo")
    public=env("PUBLIC_BASE_URL").rstrip("/")
    signup=env("SIGNUP_TOKEN")
    valid_modes={"demo","twilio"}
    if provider not in valid_modes:raise RuntimeError("Unknown PHONE_PROVIDER")
    if cloud and (not db.pg or not public.startswith("https://") or len(signup)<24 or provider!="twilio"):
        raise RuntimeError("Cloud requires PostgreSQL, HTTPS PUBLIC_BASE_URL, TWILIO provider and a strong SIGNUP_TOKEN.")
    if provider=="twilio" and (not env("TWILIO_AUTH_TOKEN") or not env("TWILIO_ACCOUNT_SID") or not public.startswith("https://")):
        raise RuntimeError("Twilio requires credentials and a public HTTPS URL")
    @asynccontextmanager
    async def lifespan(app):
        db.init()
        if provider=="twilio":
            numbers=[n.strip() for n in env("TWILIO_NUMBER_POOL").split(",") if n.strip()]
            if any(not E164.fullmatch(n) for n in numbers):raise RuntimeError("TWILIO_NUMBER_POOL must contain E.164 numbers")
            with db.tx(True) as c:
                for n in numbers:
                    c.execute("INSERT INTO numbers(number,provider) VALUES (?,?) ON CONFLICT(number) DO NOTHING",(n,"twilio"))
        yield

    app=FastAPI(title="PnP Sales Service", lifespan=lifespan, docs_url=None if cloud else "/docs",redoc_url=None,openapi_url=None if cloud else "/openapi.json")
    app.mount("/static",StaticFiles(directory=STATIC),name="static")
    limiter=defaultdict(deque); guard=threading.Lock()
    def throttle(request, namespace, limit=15, seconds=60):
        # Trust no client-supplied forwarding headers. Keep memory bounded.
        host=request.client.host if request.client else "unknown"
        key=(namespace,host); current=time.monotonic()
        with guard:
            if len(limiter)>10000: limiter.clear()
            bucket=limiter[key]
            while bucket and bucket[0]<current-seconds:bucket.popleft()
            if len(bucket)>=limit:raise HTTPException(429,"Bitte später erneut versuchen.")
            bucket.append(current)

    @app.middleware("http")
    async def headers(request, call_next):
        if request.headers.get("content-length","").isdigit() and int(request.headers["content-length"])>9_000_000:
            return JSONResponse({"detail":"Anfrage zu groß."},413)
        response=await call_next(request)
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["X-Frame-Options"]="DENY"
        response.headers["Referrer-Policy"]="no-referrer"
        response.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        if request.url.path.startswith("/api/"):response.headers["Cache-Control"]="no-store"
        return response

    def auth(request,write=False):return authenticate(request,db,write)
    def cookie(user_id):
        with db.tx(True) as c:token,csrf=create_session(c,user_id)
        res=JSONResponse({"ok":True,"csrf":csrf})
        res.set_cookie("pnp_sales_session",token,httponly=True,secure=cloud,samesite="strict",max_age=86400,path="/")
        return res

    @app.get("/")
    def index(): return FileResponse(STATIC/"index.html")
    @app.get("/health")
    def health():
        with db.tx() as c:c.one("SELECT 1 AS ok")
        return {"ok":True}
    @app.post("/api/register")
    def register(data:Registration,request:Request):
        throttle(request,"register",6,300)
        if signup and not hmac.compare_digest(signup,data.signup_token):raise HTTPException(403,"Ungültiger Registrierungscode.")
        email=data.email.strip().lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",email) or not data.name.strip():raise HTTPException(400,"Bitte gültige Daten eingeben.")
        tenant,user=uid(),uid()
        with db.tx(True) as c:
            if c.one("SELECT id FROM users WHERE email=?",(email,)):raise HTTPException(409,"Konto existiert bereits.")
            c.execute("INSERT INTO tenants(id,name,greeting) VALUES (?,?,?)",(tenant,data.name.strip(),"Guten Tag! Sie sprechen mit der KI-Verkaufsassistenz. Welches Produkt interessiert Sie?"))
            cur=c.execute("INSERT INTO users VALUES (?,?,?,?) ON CONFLICT(email) DO NOTHING",(user,tenant,email,hash_password(data.password)))
            if cur.rowcount!=1:raise HTTPException(409,"Konto existiert bereits.")
            db.provision_business(tenant)
            c.execute("UPDATE tenants SET storage_version=1 WHERE id=?",(tenant,))
        return cookie(user)
    @app.post("/api/login")
    def login(data:Credentials,request:Request):
        throttle(request,"login",12,60)
        with db.tx() as c:user=c.one("SELECT * FROM users WHERE email=?",(data.email.strip().lower(),))
        if not user or not verify_password(data.password,user["password"]):raise HTTPException(401,"Anmeldung fehlgeschlagen.")
        return cookie(user["id"])
    @app.post("/api/logout")
    def logout(request:Request):
        auth(request,True)
        with db.tx(True) as c:c.execute("DELETE FROM sessions WHERE token_hash=?",(digest(request.cookies["pnp_sales_session"]),))
        res=JSONResponse({"ok":True});res.delete_cookie("pnp_sales_session",path="/");return res
    @app.get("/api/dashboard")
    def dashboard(request:Request):
        user=auth(request);tenant_id=user["tenant_id"]
        with db.tx() as c:
            number=c.one("SELECT number,provider FROM numbers WHERE tenant_id=?",(tenant_id,))
        with db.business_tx(tenant_id) as (tenant,c):
            products=all_products(c)
            orders=order_rows(c,tenant_id)
            return {"csrf":user["csrf"],"email":user["email"],"tenant":tenant,"number":number,
                    "faqs":c.all("SELECT id,question,answer FROM faqs WHERE tenant_id=? ORDER BY question",(tenant_id,)),
                    "products":products,"orders":orders,"order_count":c.one("SELECT COUNT(*) AS n FROM orders WHERE tenant_id=? AND status!='cancelled'",(tenant_id,))["n"],
                    "calls":c.all("SELECT id,provider,started,updated,closed FROM calls WHERE tenant_id=? ORDER BY started DESC LIMIT 30",(tenant_id,)),
                    "phone_provider":provider,"oga_voice":oga_configured(),"signup_required":bool(signup)}

    @app.post("/api/catalog/import")
    async def import_catalog(request:Request,file:UploadFile=File(...)):
        user=auth(request,True);throttle(request,"catalog",10,60)
        try:
            rows=parse_catalog(await file.read(2_000_001))
        except ValueError as exc:raise HTTPException(422,str(exc))
        finally:await file.close()
        with db.business_tx(user["tenant_id"],True) as (_,c):overwrite(c,rows)
        return {"imported":len(rows)}

    @app.get("/api/orders/export")
    def export(request:Request):
        user=auth(request)
        with db.business_tx(user["tenant_id"]) as (_,c):content=export_orders(order_rows(c,user["tenant_id"]))
        return Response(content,media_type="text/csv; charset=utf-8",headers={"Content-Disposition":"attachment; filename=pnp-bestellungen.csv"})

    @app.put("/api/orders/{oid}/status")
    def status(oid:str,data:OrderStatus,request:Request):
        user=auth(request,True)
        with db.business_tx(user["tenant_id"],True) as (_,c):
            if c.execute("UPDATE orders SET status=? WHERE id=? AND tenant_id=?",(data.status,oid,user["tenant_id"])).rowcount!=1:
                raise HTTPException(404,"Bestellung nicht gefunden.")
        return {"ok":True}

    @app.post("/api/settings")
    def settings(data:Settings,request:Request):
        user=auth(request,True)
        with db.tx(True) as c:
            c.lock_tenant(user["tenant_id"])
            values=data.model_dump(exclude_unset=True)
            columns=("name","minimum_order_cents","shipping_fee_cents","free_shipping_from_cents","delivery_info")
            fields=[k for k in columns if k in values]
            c.execute("UPDATE tenants SET "+",".join(k+"=?" for k in fields)+" WHERE id=?",tuple(values[k] for k in fields)+(user["tenant_id"],))
        return {"ok":True}

    @app.post("/api/knowledge/dialog")
    def dialog_texts(data:DialogTexts,request:Request):
        user=auth(request,True)
        with db.tx(True) as c:
            c.lock_tenant(user["tenant_id"])
            c.execute("UPDATE tenants SET greeting=?,note_prompt=?,farewell=? WHERE id=?",
                      (data.greeting,data.note_prompt,data.farewell,user["tenant_id"]))
        return {"ok":True}

    @app.post("/api/number/activate")
    def activate(request:Request):
        user=auth(request,True);tid=user["tenant_id"]
        with db.tx(True) as c:
            c.lock_tenant(tid)
            existing=c.one("SELECT number,provider FROM numbers WHERE tenant_id=?",(tid,))
            if existing:return existing
            if provider=="demo":
                number="DEMO-"+uid()[:10].upper()
                c.execute("INSERT INTO numbers VALUES (?,?,?)",(number,"demo",tid))
            else:
                number_row=c.one("SELECT number FROM numbers WHERE provider='twilio' AND tenant_id IS NULL ORDER BY number LIMIT 1"+(" FOR UPDATE SKIP LOCKED" if c.pg else ""))
                if not number_row:raise HTTPException(409,"Derzeit keine freigegebene Nummer verfügbar.")
                number=number_row["number"]
                c.execute("UPDATE numbers SET tenant_id=? WHERE number=? AND tenant_id IS NULL",(tid,number))
            return {"number":number,"provider":provider}
    @app.post("/api/faqs")
    def create_faq(data:FAQ,request:Request):
        user=auth(request,True);fid=uid()
        with db.business_tx(user["tenant_id"],True) as (_,c):
            if c.one("SELECT COUNT(*) AS n FROM faqs WHERE tenant_id=?",(user["tenant_id"],))["n"]>=200:raise HTTPException(409,"FAQ-Limit erreicht.")
            c.execute("INSERT INTO faqs VALUES (?,?,?,?)",(fid,user["tenant_id"],data.question.strip(),data.answer.strip()))
        return {"id":fid}
    @app.put("/api/faqs/{fid}")
    def edit_faq(fid:str,data:FAQ,request:Request):
        user=auth(request,True)
        with db.business_tx(user["tenant_id"],True) as (_,c):
            if c.execute("UPDATE faqs SET question=?,answer=? WHERE id=? AND tenant_id=?",(data.question.strip(),data.answer.strip(),fid,user["tenant_id"])).rowcount!=1:
                raise HTTPException(404,"FAQ nicht gefunden.")
        return {"ok":True}
    @app.delete("/api/faqs/{fid}")
    def delete_faq(fid:str,request:Request):
        user=auth(request,True)
        with db.business_tx(user["tenant_id"],True) as (_,c):
            if c.execute("DELETE FROM faqs WHERE id=? AND tenant_id=?",(fid,user["tenant_id"])).rowcount!=1:raise HTTPException(404,"FAQ nicht gefunden.")
        return {"ok":True}
    @app.post("/api/documents/preview")
    async def document(request:Request,file:UploadFile=File(...)):
        auth(request,True);throttle(request,"document",10,60)
        try:text=extract_document(file.filename or "",await file.read(5_000_001))
        except Exception:raise HTTPException(400,"Datei nicht lesbar. Unterstützt: TXT/PDF/DOCX bis 5 MB, 50 PDF-Seiten und 50.000 Zeichen.")
        finally:await file.close()
        # Explicit review before importing into the knowledge base.
        return {"text":text}
    @app.post("/api/documents/commit")
    def commit_document(data:DocumentText,request:Request):
        user=auth(request,True)
        chunks=[]
        remaining=data.text.strip()
        while remaining:
            if len(remaining)<=1400: chunks.append(remaining);break
            boundary=remaining.rfind(" ",0,1400)
            if boundary<500:boundary=1400
            chunks.append(remaining[:boundary].strip());remaining=remaining[boundary:].strip()
        if not chunks:raise HTTPException(400,"Leerer Dokumenttext.")
        with db.business_tx(user["tenant_id"],True) as (_,c):
            if c.one("SELECT COUNT(*) AS n FROM faqs WHERE tenant_id=?",(user["tenant_id"],))["n"]+len(chunks)>200:raise HTTPException(409,"FAQ-Limit erreicht.")
            for i,chunk in enumerate(chunks,1):
                c.execute("INSERT INTO faqs VALUES (?,?,?,?)",(uid(),user["tenant_id"],f"{data.name} · Abschnitt {i}",chunk))
        return {"imported":len(chunks)}
    def new_call(c,tenant,callid,kind,caller):
        state=start_state();state["last_reply"]=tenant["greeting"]
        t=int(time.time())
        c.execute("INSERT INTO calls(id,tenant_id,provider,caller,state,started,updated) VALUES (?,?,?,?,?,?,?)",
                  (callid,tenant["id"],kind,caller,json.dumps(state),t,t))
        return state
    def owned_call(c,tid,cid,allow_closed=False):
        call=c.one("SELECT * FROM calls WHERE id=? AND tenant_id=? AND provider='browser'",(cid,tid))
        if not call or (call["closed"] and not allow_closed) or call["started"]<time.time()-3600:raise HTTPException(404,"Testgespräch nicht verfügbar.")
        return call
    def finish_call(c,tenant,call):
        # Discard unconfirmed proposals. Preserve the farewell for browser TTS.
        state=start_state()
        state["turn"]=json.loads(call["state"])["turn"]+1
        state["last_reply"]=tenant["farewell"]
        c.execute("UPDATE calls SET state=?,closed=1,updated=? WHERE id=? AND tenant_id=?",
                  (json.dumps(state),int(time.time()),call["id"],tenant["id"]))
        return {"reply":state["last_reply"],"pending":None,"closed":True}

    def turn(c,tenant,call,message,model_faq=None):
        if is_farewell(message):return finish_call(c,tenant,call)
        state=json.loads(call["state"])
        if state["turn"]>=50:raise HTTPException(409,"Gesprächslimit erreicht.")
        reply=respond(c,tenant,call,state,message,model_faq)
        state["last_reply"]=reply;state["turn"]+=1
        c.execute("UPDATE calls SET state=?,updated=? WHERE id=? AND tenant_id=?",(json.dumps(state),int(time.time()),call["id"],tenant["id"]))
        note_stage={"name_edit":"name_correction","address_edit":"address_correction","address":"address_capture","note_choice":"choice","note_text":"text","confirmation":"confirmation"}.get(state["stage"])
        if state["stage"] in {"address","address_edit"}:
            if state.get("address_check")=="confirm":note_stage="address_confirmation"
            elif state.get("address_check")=="correction":note_stage="address_correction"
        return {"reply":reply,"pending":state["cart"] or None,"note_stage":note_stage,"stage":state["stage"]}

    @app.post("/api/test-calls")
    def begin(request:Request):
        user=auth(request,True);throttle(request,"test-start",20,60)
        with db.business_tx(user["tenant_id"],True) as (tenant,c):
            cid=uid();state=new_call(c,tenant,cid,"browser","Testanruf")
        return {"id":cid,"reply":state["last_reply"]}
    @app.post("/api/test-calls/{cid}/message")
    def message(cid:str,data:Message,request:Request):
        user=auth(request,True);throttle(request,"test-message",90,60)
        with db.business_tx(user["tenant_id"]) as (_,c):call_state=json.loads(owned_call(c,user["tenant_id"],cid)["state"])
        with db.business_tx(user["tenant_id"],True) as (tenant,c):
            call=owned_call(c,tenant["id"],cid)
            return turn(c,tenant,call,data.message)
    @app.post("/api/test-calls/{cid}/audio")
    async def audio(cid:str,request:Request,file:UploadFile=File(...)):
        user=auth(request,True);throttle(request,"voice",30,60)
        with db.business_tx(user["tenant_id"]) as (_,c):call_state=json.loads(owned_call(c,user["tenant_id"],cid)["state"])
        if not oga_configured():raise HTTPException(503,"OGA-Sprachdienst ist nicht eingerichtet.")
        raw=await file.read(8_000_001);await file.close()
        mime=(file.content_type or "").split(";")[0]
        suffix={"audio/webm":"webm","audio/ogg":"ogg","audio/wav":"wav","audio/mp4":"mp4","video/webm":"webm"}.get(mime)
        if not suffix or not raw or len(raw)>8_000_000:raise HTTPException(400,"Ungültige Audioaufnahme.")
        try:
            from starlette.concurrency import run_in_threadpool
            text=await run_in_threadpool(transcribe,raw,"recording."+suffix,mime)
        except Exception:raise HTTPException(503,"Spracherkennung nicht verfügbar.")
        with db.business_tx(user["tenant_id"],True) as (tenant,c):
            call=owned_call(c,tenant["id"],cid)
            return turn(c,tenant,call,text)|{"transcript":text}
    @app.post("/api/test-calls/{cid}/speak")
    def tts(cid:str,request:Request):
        user=auth(request,True);throttle(request,"tts",30,60)
        with db.business_tx(user["tenant_id"]) as (_,c):reply=json.loads(owned_call(c,user["tenant_id"],cid,allow_closed=True)["state"])["last_reply"]
        try:data,ctype=speak(reply)
        except Exception:raise HTTPException(503,"Sprachausgabe nicht verfügbar.")
        return Response(data,media_type=ctype)
    @app.post("/api/test-calls/{cid}/end")
    def end(cid:str,request:Request):
        user=auth(request,True)
        with db.business_tx(user["tenant_id"],True) as (tenant,c):
            call=owned_call(c,user["tenant_id"],cid)
            return finish_call(c,tenant,call)|{"ok":True}

    def twiml(text, next_turn=None, farewell="Auf Wiederhören."):
        root=ET.Element("Response")
        if next_turn is not None:
            gather=ET.SubElement(root,"Gather",{"input":"speech","language":"de-DE","speechTimeout":"auto","timeout":"7","action":public+"/webhooks/twilio/voice?turn="+str(next_turn),"method":"POST"})
            ET.SubElement(gather,"Say",{"language":"de-DE"}).text=text
            ET.SubElement(root,"Say",{"language":"de-DE"}).text="Es wurde keine Eingabe erkannt. "+farewell
        else: ET.SubElement(root,"Say",{"language":"de-DE"}).text=text
        ET.SubElement(root,"Hangup")
        return ET.tostring(root,encoding="unicode")
    @app.post("/webhooks/twilio/voice")
    async def voice(request:Request):
        if provider!="twilio":raise HTTPException(404)
        if not request.headers.get("content-type","").startswith("application/x-www-form-urlencoded"):raise HTTPException(415)
        body=await request.body()
        if len(body)>50_000:raise HTTPException(413)
        try:
            pairs=parse_qsl(body.decode(),keep_blank_values=True,max_num_fields=100)
            params=dict(pairs)
            if len(params)!=len(pairs):raise ValueError()
        except ValueError:raise HTTPException(400)
        url=public+"/webhooks/twilio/voice"+("?" + request.url.query if request.url.query else "")
        if not verify_twilio(url,params,request.headers.get("X-Twilio-Signature","")):raise HTTPException(403)
        sid=params.get("CallSid","");number=params.get("To","")
        if not re.fullmatch(r"CA[a-fA-F0-9]{32}",sid) or not E164.fullmatch(number):raise HTTPException(400)
        cid="twilio:"+sid
        try: seq=int(request.query_params.get("turn","0"))
        except ValueError:raise HTTPException(400)
        if not 0<=seq<=50:raise HTTPException(400)
        with db.tx() as c:
            assigned=c.one("SELECT tenant_id FROM numbers WHERE number=? AND provider='twilio'",(number,))
        if not assigned or not assigned["tenant_id"]:return Response(twiml("Diese Nummer ist noch nicht aktiviert."),media_type="application/xml")
        with db.business_tx(assigned["tenant_id"],True) as (tenant,c):
            call=c.one("SELECT * FROM calls WHERE id=? AND tenant_id=? AND provider='twilio'",(cid,tenant["id"]))
            if not call and seq==0:
                caller=params.get("From","")
                state=new_call(c,tenant,cid,"twilio",caller if E164.fullmatch(caller) else "Unbekannt")
                xml=twiml(state["last_reply"],1,tenant["farewell"])
            elif not call:raise HTTPException(404)
            else:
                old=c.one("SELECT reply FROM webhook_replies WHERE call_id=? AND turn=?",(cid,seq))
                if old:return Response(old["reply"],media_type="application/xml")
                state=json.loads(call["state"])
                if call["closed"] or call["started"]<time.time()-3600 or seq!=state["turn"]+1:raise HTTPException(409)
                text=params.get("SpeechResult","").strip()[:2000]
                if not text or seq>=50 or is_farewell(text):
                    xml=twiml(finish_call(c,tenant,call)["reply"])
                else:xml=twiml(turn(c,tenant,call,text)["reply"],seq+1,tenant["farewell"])
            c.execute("INSERT INTO webhook_replies VALUES (?,?,?)",(cid,seq,xml))
        return Response(xml,media_type="application/xml")
    return app

app=create_app()
