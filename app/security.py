import hashlib
import hmac
import secrets
import time
from fastapi import HTTPException, Request

def uid():
    return secrets.token_hex(16)

def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()

def hash_password(password):
    salt = secrets.token_hex(16)
    return salt + ":" + hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()

def verify_password(password, encoded):
    salt, expected = encoded.split(":")
    actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()
    return hmac.compare_digest(actual, expected)

def create_session(c, user_id):
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    c.execute("DELETE FROM sessions WHERE expires<?", (int(time.time()),))
    c.execute("INSERT INTO sessions VALUES (?,?,?,?)", (digest(token), user_id, csrf, int(time.time())+86400))
    return token, csrf

def authenticate(request: Request, db, write=False):
    token = request.cookies.get("pnp_sales_session", "")
    with db.tx() as c:
        user = c.one("""SELECT u.id, u.tenant_id, u.email, s.csrf FROM users u
                        JOIN sessions s ON s.user_id=u.id WHERE s.token_hash=? AND s.expires>?""",
                     (digest(token), int(time.time())))
    if not user:
        raise HTTPException(401, "Bitte anmelden.")
    if write and not hmac.compare_digest(user["csrf"], request.headers.get("X-CSRF-Token", "")):
        raise HTTPException(403, "Ungültige Sitzung.")
    return user
