"""One schema and transaction boundary for SQLite (local) and PostgreSQL (cloud)."""
import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS tenants (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, greeting TEXT NOT NULL,
 storage_version INTEGER NOT NULL DEFAULT 0,
 farewell TEXT NOT NULL DEFAULT 'Vielen Dank für Ihren Anruf. Auf Wiederhören!',
 note_prompt TEXT NOT NULL DEFAULT 'Möchten Sie eine Notiz zu Ihren Zustellwünschen oder Sonderwünschen hinzufügen?',
 minimum_order_cents INTEGER NOT NULL DEFAULT 0 CHECK(minimum_order_cents>=0),
 shipping_fee_cents INTEGER NOT NULL DEFAULT 0 CHECK(shipping_fee_cents>=0),
 free_shipping_from_cents INTEGER CHECK(free_shipping_from_cents>=0),
 delivery_info TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS users (
 id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenants(id),
 email TEXT NOT NULL UNIQUE, password TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
 token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
 csrf TEXT NOT NULL, expires BIGINT NOT NULL);
CREATE TABLE IF NOT EXISTS numbers (
 number TEXT PRIMARY KEY, provider TEXT NOT NULL, tenant_id TEXT UNIQUE REFERENCES tenants(id));
"""
class DB:
    def __init__(self, path=None):
        self.url = path or os.getenv("DATABASE_URL", "sqlite:///data/sales.db")
        self.pg = self.url.startswith(("postgresql://", "postgres://"))
        if not self.pg:
            if not self.url.startswith("sqlite:///"):
                raise ValueError("Unsupported DATABASE_URL")
            self.path = self.url.removeprefix("sqlite:///")
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def tx(self, write=False):
        if self.pg:
            import psycopg
            from psycopg.rows import dict_row
            con = psycopg.connect(self.url, row_factory=dict_row)
        else:
            con = sqlite3.connect(self.path, timeout=15, isolation_level=None)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA foreign_keys=ON")
        try:
            if not self.pg:
                con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield Conn(con, self.pg)
            con.commit()
        except BaseException:
            con.rollback()
            raise
        finally:
            con.close()

    def business(self, tid):
        if not re.fullmatch(r"[a-f0-9]{32}", tid):
            raise ValueError("Invalid internal tenant identifier")
        if self.pg:
            from psycopg.conninfo import conninfo_to_dict, make_conninfo
            settings=conninfo_to_dict(self.url)
            settings["dbname"]="pnp_"+tid
            # DB supports a PostgreSQL connection string as well as URI.
            target=object.__new__(DB)
            target.url=make_conninfo(**settings)
            target.pg=True
            return target
        root=Path(self.path).parent/(Path(self.path).stem+".tenants")
        return DB("sqlite:///"+str(root/("pnp_"+tid+".sqlite3")))

    def provision_business(self, tid):
        target=self.business(tid)
        if self.pg:
            import psycopg
            from psycopg import sql
            name="pnp_"+tid
            # Database creation cannot run in a transaction. Serialize provisioners.
            with psycopg.connect(self.url, autocommit=True) as con:
                con.execute("SELECT pg_advisory_lock(726095)")
                try:
                    if not con.execute("SELECT 1 FROM pg_database WHERE datname=%s",(name,)).fetchone():
                        con.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
                    con.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(sql.Identifier(name)))
                finally:
                    con.execute("SELECT pg_advisory_unlock(726095)")
        with target.tx(True) as c:
            if target.pg:
                c.execute("SELECT pg_advisory_xact_lock(726096)")
            for statement in BUSINESS_SCHEMA.split(";"):
                if statement.strip():c.execute(statement)
            c.execute("INSERT INTO tenant_identity VALUES (?) ON CONFLICT(id) DO NOTHING",(tid,))
            c.assert_owner(tid)
            upgrade_catalog(c)
            upgrade_orders(c)
        return target

    @contextmanager
    def business_tx(self, tid, write=False):
        with self.tx(write) as registry:
            tenant=registry.lock_tenant(tid) if write else registry.one("SELECT * FROM tenants WHERE id=?",(tid,))
            if not tenant or tenant["storage_version"]!=1:
                raise RuntimeError("Tenant database not provisioned")
            with self.business(tid).tx(write) as c:
                c.assert_owner(tid)
                if write and c.pg:
                    c.one("SELECT id FROM business_lock WHERE id=1 FOR UPDATE")
                yield tenant,c

    def init(self):
        with self.tx(True) as c:
            if self.pg:c.execute("SELECT pg_advisory_xact_lock(726094)")
            for statement in SCHEMA.split(";"):
                if statement.strip():c.execute(statement)
            upgrade_tenants(c)
            # Upgrade only already provisioned businesses and verify DB ownership.
            # Registry then tenant lock matches normal business transaction order.
            for tenant in c.all("SELECT id FROM tenants WHERE storage_version=1"):
                with self.business(tenant["id"]).tx(True) as business:
                    business.assert_owner(tenant["id"])
                    if business.pg:business.one("SELECT id FROM business_lock WHERE id=1 FOR UPDATE")
                    upgrade_catalog(business)
                    upgrade_orders(business)

def add_columns(c,table,definitions):
    if c.pg:
        for column,definition in definitions.items():
            c.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {definition}")
    else:
        existing={row["name"] for row in c.all(f"PRAGMA table_info({table})")}
        for column,definition in definitions.items():
            if column not in existing:c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

def upgrade_catalog(c):
    add_columns(c,"products",{"net_price_cents":"INTEGER CHECK(net_price_cents>=0)","url":"TEXT NOT NULL DEFAULT ''"})

def upgrade_tenants(c):
    add_columns(c,"tenants",{
        "minimum_order_cents":"INTEGER NOT NULL DEFAULT 0 CHECK(minimum_order_cents>=0)",
        "shipping_fee_cents":"INTEGER NOT NULL DEFAULT 0 CHECK(shipping_fee_cents>=0)",
        "free_shipping_from_cents":"INTEGER CHECK(free_shipping_from_cents>=0)",
        "delivery_info":"TEXT NOT NULL DEFAULT ''"})

def upgrade_orders(c):
    add_columns(c,"orders",{
        "subtotal_cents":"BIGINT CHECK(subtotal_cents>=0)",
        "shipping_cents":"BIGINT NOT NULL DEFAULT 0 CHECK(shipping_cents>=0)",
        "minimum_order_cents":"INTEGER NOT NULL DEFAULT 0 CHECK(minimum_order_cents>=0)",
        "free_shipping_from_cents":"INTEGER CHECK(free_shipping_from_cents>=0)"})
    # Historical totals were product-only. No retroactive shipping charges.
    c.execute("UPDATE orders SET subtotal_cents=total_cents WHERE subtotal_cents IS NULL")


class Conn:
    def __init__(self, con, pg):
        self.con, self.pg = con, pg
    def execute(self, query, params=()):
        if self.pg:
            # Parameterless DDL may contain literal question marks (dialog defaults).
            # Never translate those into psycopg placeholders.
            return self.con.execute(query.replace("?", "%s"),params) if params else self.con.execute(query)
        return self.con.execute(query,params)
    def one(self, query, params=()):
        row = self.execute(query, params).fetchone()
        return dict(row) if row is not None else None
    def all(self, query, params=()):
        return [dict(row) for row in self.execute(query, params).fetchall()]
    def assert_owner(self, tid):
        rows=self.all("SELECT id FROM tenant_identity")
        if rows!=[{"id":tid}]:raise RuntimeError("Business database identity mismatch")
    def lock_tenant(self, tenant_id):
        return self.one("SELECT * FROM tenants WHERE id=?" + (" FOR UPDATE" if self.pg else ""), (tenant_id,))

# Business databases are separate databases, not schemas or tenant-filtered views.
# Keep the old control tables only as migration sources for v1 installations.
BUSINESS_SCHEMA = """
CREATE TABLE IF NOT EXISTS tenant_identity (id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS business_lock (id INTEGER PRIMARY KEY);
INSERT INTO business_lock VALUES (1) ON CONFLICT(id) DO NOTHING;
CREATE TABLE IF NOT EXISTS faqs (
 id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenant_identity(id),
 question TEXT NOT NULL, answer TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS calls (
 id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenant_identity(id),
 provider TEXT NOT NULL, caller TEXT NOT NULL, state TEXT NOT NULL,
 started BIGINT NOT NULL, updated BIGINT NOT NULL, closed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS products (
 sku TEXT PRIMARY KEY, name TEXT NOT NULL, price_cents INTEGER NOT NULL CHECK(price_cents>=0),
 description TEXT NOT NULL, additional_info TEXT NOT NULL,
 net_price_cents INTEGER CHECK(net_price_cents>=0), url TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS orders (
 id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL REFERENCES tenant_identity(id),
 call_id TEXT REFERENCES calls(id), customer_name TEXT NOT NULL, address TEXT NOT NULL,
 notes TEXT NOT NULL, total_cents BIGINT NOT NULL, status TEXT NOT NULL DEFAULT 'received',
 source TEXT NOT NULL, created BIGINT NOT NULL,
 subtotal_cents BIGINT CHECK(subtotal_cents>=0),
 shipping_cents BIGINT NOT NULL DEFAULT 0 CHECK(shipping_cents>=0),
 minimum_order_cents INTEGER NOT NULL DEFAULT 0 CHECK(minimum_order_cents>=0),
 free_shipping_from_cents INTEGER CHECK(free_shipping_from_cents>=0));
CREATE TABLE IF NOT EXISTS order_items (
 order_id TEXT NOT NULL REFERENCES orders(id), sku TEXT NOT NULL, name TEXT NOT NULL,
 quantity INTEGER NOT NULL CHECK(quantity>0), price_cents INTEGER NOT NULL,
 PRIMARY KEY(order_id,sku));
CREATE INDEX IF NOT EXISTS order_created ON orders(created);
CREATE TABLE IF NOT EXISTS webhook_replies (
 call_id TEXT NOT NULL REFERENCES calls(id), turn INTEGER NOT NULL,
 reply TEXT NOT NULL, PRIMARY KEY(call_id, turn));
"""
