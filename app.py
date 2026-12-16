import os, sqlite3, math, random, datetime as dt
from functools import wraps
from flask import Flask, g, render_template, request, redirect, session, flash, url_for
from markupsafe import Markup, escape
from produce_catalog import CATALOG
from werkzeug.security import generate_password_hash as gh, check_password_hash as ch
import pandas as pd

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "change-this-secret")
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agri.db")
STATUS = ["Placed", "Confirmed", "Out for delivery", "Delivered"]

def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB); g.db.row_factory = sqlite3.Row
    return g.db

@app.teardown_appcontext
def close(e):
    d = g.pop("db", None)
    if d: d.close()

def q(sql, a=(), one=False):
    r = db().execute(sql, a).fetchall()
    return (r[0] if r else None) if one else r

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name, email UNIQUE, pw, role, address, lat REAL, lng REAL);
CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY, farmer_id INT, name, category, price REAL, stock INT, icon, active INT DEFAULT 1);
CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY, buyer_id INT, farmer_id INT, total REAL, payment, status, address, lat REAL, lng REAL, created TEXT);
CREATE TABLE IF NOT EXISTS items(order_id INT, product_id INT, qty INT, price REAL);
CREATE TABLE IF NOT EXISTS sales(product_id INT, day TEXT, qty INT);
"""

def init():
    c = sqlite3.connect(DB); c.executescript(SCHEMA)
    if not c.execute("select 1 from users").fetchone():
        U = [("Admin", "admin@agri.in", "admin123", "admin", "Pune", 18.52, 73.86),
             ("Organic Nashik Farms", "nashik@agri.in", "farmer123", "farmer", "Nashik, Maharashtra", 20.0, 73.78),
             ("Satara Fresh", "satara@agri.in", "farmer123", "farmer", "Satara, Maharashtra", 17.68, 74.0),
             ("Manchar Growers", "manchar@agri.in", "farmer123", "farmer", "Manchar, Maharashtra", 19.0, 73.94),
             ("Demo Buyer", "demo@agri.in", "demo123", "consumer", "Kothrud, Pune", 18.50, 73.81)]
        for n, e, p, r, a, la, lo in U:
            c.execute("insert into users(name,email,pw,role,address,lat,lng) values(?,?,?,?,?,?,?)", (n, e, gh(p), r, a, la, lo))
        P = [(2, "Organic Red Onions", "Vegetables", 28, 450, "🧅"), (3, "Hybrid Tomatoes", "Vegetables", 35, 120, "🍅"),
             (2, "Fresh Spinach (Palak)", "Vegetables", 40, 50, "🥬"), (4, "Country Potatoes (Aloo)", "Vegetables", 25, 300, "🥔"),
             (3, "Alphonso Mangoes", "Fruits", 110, 80, "🥭"), (4, "Premium Basmati Rice", "Grains", 85, 800, "🌾")]
        for f, n, cat, pr, st, ic in P:
            cur = c.execute("insert into products(farmer_id,name,category,price,stock,icon) values(?,?,?,?,?,?)", (f, n, cat, pr, st, ic))
            for d in range(30):
                c.execute("insert into sales values(?,?,?)", (cur.lastrowid, (dt.date.today() - dt.timedelta(d)).isoformat(), random.randint(3, 15)))
    c.commit(); c.close()

def gmap(la, lo): return f"https://www.google.com/maps/search/?api=1&query={la},{lo}"
def gdir(la, lo): return f"https://www.google.com/maps/dir/?api=1&destination={la},{lo}"

PDIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "produce")

def produce_files():
    return {f.rsplit(".", 1)[0]: f for f in os.listdir(PDIR)} if os.path.isdir(PDIR) else {}

def match(name):  # best catalog item whose name appears in the product name
    n = (name or "").lower()
    return max((c for c in CATALOG if c[0].lower() in n), key=lambda c: len(c[0]), default=None)

def pic(p, small=False):  # real photo if available, else emoji
    m, files = match(p["name"]), produce_files()
    if m and m[2] in files:
        return Markup('<img class="%s" src="%s" alt="%s">') % ("th" if small else "", url_for("static", filename="produce/" + files[m[2]]), p["name"])
    return escape(p["icon"] or "🌱")

def catalog_json():
    files = produce_files()
    return [dict(name=c[0], category=c[1], emoji=c[4], img=url_for("static", filename="produce/" + files[c[2]]) if c[2] in files else None) for c in CATALOG]

def me():
    return q("select * from users where id=?", (session["uid"],), True) if session.get("uid") else None

@app.context_processor
def ctx():
    return dict(me=me(), cart_n=sum(session.get("cart", {}).values()), gmap=gmap, gdir=gdir, pic=pic)

def need(*roles):
    def deco(f):
        @wraps(f)
        def w(*a, **k):
            u = me()
            if not u or u["role"] not in roles: return redirect("/login")
            return f(*a, **k)
        return w
    return deco

def prods(cat=None, s=None, limit=50):
    sql = "select p.*,u.name fname,u.address faddr,u.lat,u.lng from products p join users u on u.id=p.farmer_id where p.active=1 and p.stock>0"
    a = []
    if cat: sql += " and category=?"; a.append(cat)
    if s: sql += " and p.name like ?"; a.append(f"%{s}%")
    return q(sql + " limit ?", a + [limit])

def hav(a, b):
    p = math.pi / 180
    d = math.sin((b[0]-a[0])*p/2)**2 + math.cos(a[0]*p)*math.cos(b[0]*p)*math.sin((b[1]-a[1])*p/2)**2
    return 2 * 6371 * math.asin(math.sqrt(d))

def plan(origin, stops):  # nearest-neighbour route
    left, cur, out, km = list(stops), origin, [], 0
    while left:
        n = min(left, key=lambda s: hav(cur, (s["lat"], s["lng"])))
        km += hav(cur, (n["lat"], n["lng"])); out.append(n); left.remove(n); cur = (n["lat"], n["lng"])
    return out, round(km, 1)

def forecast(pid):  # 7-day moving average (Pandas)
    r = q("select day, sum(qty) qty from sales where product_id=? group by day order by day", (pid,))
    return round(pd.Series([x["qty"] for x in r]).tail(7).mean(), 1) if r else 0

@app.route("/")
def home():
    return render_template("home.html", prods=prods(limit=3), farmers=q("select * from users where role='farmer'"))

@app.route("/shop")
def shop():
    cat, s = request.args.get("cat"), request.args.get("q")
    return render_template("shop.html", prods=prods(cat, s), cat=cat)

@app.post("/cart/add/<int:pid>")
def cart_add(pid):
    c = session.get("cart", {}); c[str(pid)] = c.get(str(pid), 0) + int(request.form.get("qty", 1))
    session["cart"] = c; flash("Added to cart")
    return redirect(request.referrer or "/shop")

@app.route("/cart/remove/<pid>")
def cart_rm(pid):
    c = session.get("cart", {}); c.pop(pid, None); session["cart"] = c
    return redirect("/cart")

def cart_items():
    out = []
    for pid, n in session.get("cart", {}).items():
        p = q("select p.*,u.name fname from products p join users u on u.id=p.farmer_id where p.id=?", (pid,), True)
        if p: out.append((p, n))
    return out

@app.route("/cart")
def cart():
    items = cart_items()
    return render_template("cart.html", items=items, sub=sum(p["price"]*n for p, n in items))

@app.post("/checkout")
@need("consumer", "bulk")
def checkout():
    u, items = me(), cart_items()
    if not items: return redirect("/shop")
    fee = 150 if request.form.get("delivery") == "express" else 80
    pay = "Cash on delivery" if request.form.get("payment") == "cod" else "Paid (demo)"
    addr, by, today = request.form.get("address") or u["address"], {}, dt.date.today().isoformat()
    for p, n in items: by.setdefault(p["farmer_id"], []).append((p, min(n, p["stock"])))
    for fid, rows in by.items():
        sub = sum(p["price"]*n for p, n in rows)
        cur = db().execute("insert into orders(buyer_id,farmer_id,total,payment,status,address,lat,lng,created) values(?,?,?,?,?,?,?,?,?)",
                           (u["id"], fid, round(sub*1.02+fee, 2), pay, "Placed", addr, u["lat"], u["lng"], today))
        for p, n in rows:
            db().execute("insert into items values(?,?,?,?)", (cur.lastrowid, p["id"], n, p["price"]))
            db().execute("update products set stock=stock-? where id=?", (n, p["id"]))
            db().execute("insert into sales values(?,?,?)", (p["id"], today, n))
    db().commit(); session["cart"] = {}; flash("Order placed!")
    return redirect("/orders")

@app.route("/orders")
@need("consumer", "bulk")
def orders():
    o = q("select o.*,u.name fname,u.lat flat,u.lng flng from orders o join users u on u.id=o.farmer_id where buyer_id=? order by o.id desc", (me()["id"],))
    return render_template("orders.html", orders=o)

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = q("select * from users where email=?", (request.form["email"],), True)
        if u and ch(u["pw"], request.form["password"]):
            session["uid"] = u["id"]
            return redirect({"farmer": "/farmer", "admin": "/admin"}.get(u["role"], "/shop"))
        flash("Wrong email or password")
    return render_template("login.html")

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        f = request.form
        try:
            db().execute("insert into users(name,email,pw,role,address,lat,lng) values(?,?,?,?,?,?,?)",
                         (f["name"], f["email"], gh(f["password"]), f["role"], f["address"], f.get("lat") or None, f.get("lng") or None))
            db().commit(); flash("Account created, please log in"); return redirect("/login")
        except sqlite3.IntegrityError:
            flash("Email already registered")
    return render_template("register.html")

@app.route("/logout")
def logout():
    session.clear(); return redirect("/")

@app.route("/farmer", methods=["GET", "POST"])
@need("farmer")
def farmer():
    u = me()
    if request.method == "POST":
        f = request.form
        db().execute("insert into products(farmer_id,name,category,price,stock,icon) values(?,?,?,?,?,?)",
                     (u["id"], f["name"], f["category"], f["price"], f["stock"], (match(f["name"]) or (0, 0, 0, 0, "🌱"))[4]))
        db().commit(); flash("Product added")
    ps = q("select * from products where farmer_id=?", (u["id"],))
    os_ = q("select o.*,u.name bname from orders o join users u on u.id=o.buyer_id where farmer_id=? order by o.id desc", (u["id"],))
    st = dict(earn=sum(o["total"] for o in os_ if o["status"] == "Delivered"), active=sum(p["active"] for p in ps),
              pend=sum(o["status"] in ("Placed", "Confirmed") for o in os_), done=sum(o["status"] == "Delivered" for o in os_))
    fc = [(p, forecast(p["id"])) for p in ps]
    route = None
    if request.args.get("route") and u["lat"]:
        stops = [o for o in os_ if o["status"] != "Delivered" and o["lat"]]
        if stops:
            out, km = plan((u["lat"], u["lng"]), stops)
            pts = [f'{s["lat"]},{s["lng"]}' for s in out[:9]]
            link = f'https://www.google.com/maps/dir/?api=1&origin={u["lat"]},{u["lng"]}&destination={pts[-1]}&waypoints={"|".join(pts[:-1])}'
            route = dict(stops=out, km=km, link=link)
    return render_template("farmer.html", ps=ps, os=os_, st=st, fc=fc, route=route, STATUS=STATUS, catalog=catalog_json())

@app.post("/farmer/order/<int:oid>")
@need("farmer")
def set_status(oid):
    db().execute("update orders set status=? where id=? and farmer_id=?", (request.form["status"], oid, me()["id"]))
    db().commit(); return redirect("/farmer")

@app.route("/admin")
@need("admin")
def admin():
    m = dict(gmv=q("select coalesce(sum(total),0) s from orders", one=True)["s"],
             farmers=q("select count(*) c from users where role='farmer'", one=True)["c"],
             active=q("select count(*) c from orders where status!='Delivered'", one=True)["c"],
             buyers=q("select count(*) c from users where role in ('consumer','bulk')", one=True)["c"])
    tx = q("select o.*,f.name fname,b.name bname,f.lat flat,f.lng flng from orders o join users f on f.id=o.farmer_id join users b on b.id=o.buyer_id order by o.id desc limit 20")
    return render_template("admin.html", m=m, tx=tx)

init()  # creates the database when the app loads (also under gunicorn / PythonAnywhere)

if __name__ == "__main__":
    app.run(debug=True)
