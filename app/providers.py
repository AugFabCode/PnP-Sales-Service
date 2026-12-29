"""Provider edges. OGA role reuse is optional; no model download or cloud fallback."""
import json
import os
import re
import time
import httpx
import hmac
import hashlib
import base64

def env(key, default=""):
    return os.getenv(key,default).strip()

def oga_configured():
    return bool(env("OGA_BASE_URL") and (env("OGA_TOKEN") or (env("OGA_USERNAME") and env("OGA_PASSWORD"))))

def oga(path, method="GET", **kwargs):
    base=env("OGA_BASE_URL").rstrip("/")
    if not oga_configured(): raise RuntimeError("OGA nicht konfiguriert")
    with httpx.Client(timeout=40,follow_redirects=False) as client:
        token=env("OGA_TOKEN")
        if not token:
            r=client.post(base+"/api/auth/login",json={"username":env("OGA_USERNAME"),"password":env("OGA_PASSWORD")})
            r.raise_for_status(); token=r.json()["token"]
        r=client.request(method,base+path,headers={"Authorization":"Bearer "+token},**kwargs)
        r.raise_for_status()
        return r

def transcribe(data, filename, content_type):
    response=oga("/api/stt","POST",files={"file":(filename,data,content_type)},data={"language":"de"})
    value=response.json().get("text")
    if not isinstance(value,str) or not value.strip() or len(value)>2000: raise ValueError("Keine verständliche Aufnahme.")
    return value.strip()

def speak(text):
    r=oga("/api/tts","POST",json={"text":text[:3000],"voice":env("OGA_TTS_VOICE") or None,"speed":1.0,"language":"de"})
    content_type=r.headers.get("content-type","").split(";")[0]
    if content_type not in {"audio/wav","audio/x-wav","audio/mpeg","audio/ogg","audio/mp4"} or len(r.content)>15_000_000:
        raise ValueError("Ungültige Audioantwort")
    return r.content,content_type

def twilio_signature(url, params, token):
    # Twilio's form request signing: exact externally visible URL, then
    # sorted parameter names and values. Reject repeated form keys upstream.
    raw=url+"".join(key+params[key] for key in sorted(params))
    return base64.b64encode(hmac.new(token.encode(),raw.encode(),hashlib.sha1).digest()).decode()

def verify_twilio(url, params, signature):
    token=env("TWILIO_AUTH_TOKEN")
    account=env("TWILIO_ACCOUNT_SID")
    return bool(token and account and params.get("AccountSid")==account and hmac.compare_digest(twilio_signature(url,params,token),signature))

