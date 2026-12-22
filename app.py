import hashlib
import hmac
import os
import secrets
import sqlite3
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DATABASE = os.path.join(BASE_DIR, "database.db")
UPLOAD_FOLDER = os.path.join(BASE_DIR, "static", "uploads")
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp"}
MAX_CONTENT_LENGTH = 5 * 1024 * 1024
CONVENIENCE_FEE = 2.0
CATEGORIES = [
    "Books",
    "Electronics",
    "Stationery",
    "Sports",
    "Vehicles",
    "Appliances",
    "Clothing",
    "Accessories",
    "Other",
]
PERIODS = ["hour", "day", "week"]
EXCHANGE_TYPES = ["Rental", "Barter", "Free"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS students (
    student_id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    phone_number TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS items (
    item_id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    item_name TEXT NOT NULL,
    category TEXT NOT NULL,
    image TEXT,
    exchange_type TEXT NOT NULL CHECK (exchange_type IN ('Rental', 'Barter', 'Free')),
    rental_amount REAL NOT NULL DEFAULT 0,
    rental_period TEXT,
    expected_exchange TEXT,
    contact_number TEXT NOT NULL,
    availability TEXT NOT NULL DEFAULT 'Available',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS requests (
    request_id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL REFERENCES items(item_id) ON DELETE CASCADE,
    requester_id INTEGER NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    owner_id INTEGER NOT NULL REFERENCES students(student_id) ON DELETE CASCADE,
    request_status TEXT NOT NULL DEFAULT 'Pending',
    request_date TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS transactions (
    transaction_id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL REFERENCES requests(request_id) ON DELETE CASCADE,
    rental_amount REAL NOT NULL DEFAULT 0,
    convenience_fee REAL NOT NULL DEFAULT 0,
    total_amount REAL NOT NULL DEFAULT 0,
    transaction_type TEXT NOT NULL,
    duration TEXT,
    payment_status TEXT NOT NULL,
    transaction_status TEXT NOT NULL,
    transaction_date TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def init_db():
    os.makedirs(UPLOAD_FOLDER, exist_ok=True)
    conn = sqlite3.connect(DATABASE)
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="CampusLoop", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))


def money_filter(value):
    return "₹{:.2f}".format(float(value or 0))


def terms_filter(item):
    if item["exchange_type"] == "Rental":
        return "₹{:.2f} per {}".format(item["rental_amount"], item["rental_period"])
    if item["exchange_type"] == "Barter":
        return "Exchange for: {}".format(item["expected_exchange"])
    return "Free lending"


def type_label_filter(value):
    return "Free lending" if value == "Free" else value


templates.env.filters["money"] = money_filter
templates.env.filters["terms"] = terms_filter
templates.env.filters["type_label"] = type_label_filter


def query(db: sqlite3.Connection, sql: str, args=(), one: bool = False):
    cur = db.execute(sql, args)
    rows = cur.fetchall()
    cur.close()
    if one:
        return rows[0] if rows else None
    return rows


@app.middleware("http")
async def db_and_user_middleware(request: Request, call_next):
    db = sqlite3.connect(DATABASE)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    request.state.db = db
    request.state.user = None
    request.state.pending_count = 0
    try:
        student_id = request.session.get("student_id")
        if student_id:
            user = query(db, "SELECT * FROM students WHERE student_id = ?", (student_id,), one=True)
            if user is None:
                request.session.clear()
            else:
                request.state.user = user
                row = query(
                    db,
                    "SELECT COUNT(*) AS c FROM requests WHERE owner_id = ? AND request_status = 'Pending'",
                    (user["student_id"],),
                    one=True,
                )
                request.state.pending_count = row["c"] if row else 0
        response = await call_next(request)
        return response
    finally:
        db.close()


# SessionMiddleware must be added after db_and_user_middleware so it runs outermost.
app.add_middleware(
    SessionMiddleware,
    secret_key=os.environ.get("SECRET_KEY", "campusloop-secret-key"),
    max_age=86400 * 7,
)


def flash(request: Request, message: str, category: str = "info"):
    flashes = list(request.session.get("_flashes", []))
    flashes.append((category, message))
    request.session["_flashes"] = flashes


def pop_flashes(request: Request):
    return request.session.pop("_flashes", [])


def render(request: Request, template_name: str, context: dict | None = None, status_code: int = 200):
    ctx = {
        "user": request.state.user,
        "pending_count": request.state.pending_count,
        "flashes": pop_flashes(request),
    }
    if context:
        ctx.update(context)
    return templates.TemplateResponse(request=request, name=template_name, context=ctx, status_code=status_code)


def redirect_to(request: Request, route_name: str, **path_params) -> RedirectResponse:
    return RedirectResponse(url=request.url_for(route_name, **path_params), status_code=303)


def require_login(request: Request) -> RedirectResponse | None:
    if request.state.user is None:
        flash(request, "Please log in to continue.", "error")
        return redirect_to(request, "login")
    return None


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    iterations = 260000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations).hex()
    return f"pbkdf2:sha256:{iterations}${salt}${digest}"


def verify_password(stored_hash: str, password: str) -> bool:
    try:
        method, salt, expected = stored_hash.split("$", 2)
        parts = method.split(":")
        if len(parts) == 3 and parts[0] == "pbkdf2":
            algo = parts[1]
            iterations = int(parts[2])
            digest = hashlib.pbkdf2_hmac(algo, password.encode("utf-8"), salt.encode("utf-8"), iterations).hex()
            return hmac.compare_digest(digest, expected)
    except (ValueError, TypeError):
        return False
    return False


def valid_phone(value: str) -> bool:
    return value.isdigit() and len(value) == 10


async def save_image(file: UploadFile | None) -> str | None:
    if not file or not file.filename:
        return None
    if "." not in file.filename:
        raise ValueError("Invalid filename")
    extension = file.filename.rsplit(".", 1)[-1].lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise ValueError("Invalid extension")
    content = await file.read()
    if len(content) > MAX_CONTENT_LENGTH:
        raise ValueError("File too large")
    filename = f"{uuid.uuid4().hex}.{extension}"
    with open(os.path.join(UPLOAD_FOLDER, filename), "wb") as f:
        f.write(content)
    return filename


def remove_image(filename: str | None):
    if filename:
        path = os.path.join(UPLOAD_FOLDER, filename)
        if os.path.exists(path):
            os.remove(path)


def parse_item_form(form):
    name = str(form.get("item_name", "")).strip()
    category = str(form.get("category", ""))
    exchange = str(form.get("exchange_type", ""))
    contact = str(form.get("contact_number", "")).strip()
    amount = 0.0
    period = None
    expected = None
    if not name or len(name) > 80:
        return None, "Enter an item name of up to 80 characters."
    if category not in CATEGORIES:
        return None, "Select a category."
    if exchange not in EXCHANGE_TYPES:
        return None, "Select an exchange type."
    if not valid_phone(contact):
        return None, "Enter a valid 10-digit contact number."
    if exchange == "Rental":
        try:
            amount = float(form.get("rental_amount", ""))
        except ValueError:
            return None, "Enter a valid rental amount."
        if amount <= 0 or amount > 100000:
            return None, "Rental amount must be greater than zero."
        period = str(form.get("rental_period", ""))
        if period not in PERIODS:
            return None, "Select a rental period."
    elif exchange == "Barter":
        expected = str(form.get("expected_exchange", "")).strip()
        if not expected or len(expected) > 120:
            return None, "Enter what you expect in exchange."
    data = {
        "item_name": name,
        "category": category,
        "exchange_type": exchange,
        "rental_amount": amount,
        "rental_period": period,
        "expected_exchange": expected,
        "contact_number": contact,
    }
    return data, None


def record_transaction(db: sqlite3.Connection, req, rental_amount, fee, transaction_type, duration, payment_status, transaction_status):
    db.execute(
        """INSERT INTO transactions
        (request_id, rental_amount, convenience_fee, total_amount, transaction_type, duration, payment_status, transaction_status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (req["request_id"], rental_amount, fee, rental_amount + fee, transaction_type, duration, payment_status, transaction_status),
    )
    if transaction_status == "Confirmed":
        db.execute("UPDATE items SET availability = 'Unavailable' WHERE item_id = ?", (req["item_id"],))
        db.execute(
            "UPDATE requests SET request_status = 'Rejected' WHERE item_id = ? AND request_id != ? AND request_status = 'Pending'",
            (req["item_id"], req["request_id"]),
        )
    db.commit()


def get_checkout_request(db: sqlite3.Connection, user_id: int, request_id: int):
    req = query(
        db,
        """SELECT r.*, i.item_name, i.exchange_type, i.rental_amount, i.rental_period, i.availability,
        s.student_name AS owner_name
        FROM requests r
        JOIN items i ON i.item_id = r.item_id
        JOIN students s ON s.student_id = r.owner_id
        WHERE r.request_id = ? AND r.requester_id = ?""",
        (request_id, user_id),
        one=True,
    )
    if req is None or req["request_status"] != "Accepted" or req["availability"] != "Available":
        return None
    return req


def has_active_transaction(db: sqlite3.Connection, item_id: int, statuses: list[str]) -> bool:
    marks = ",".join("?" for _ in statuses)
    row = query(
        db,
        f"""SELECT 1 FROM transactions t JOIN requests r ON r.request_id = t.request_id
        WHERE r.item_id = ? AND t.transaction_status IN ({marks})""",
        (item_id, *statuses),
        one=True,
    )
    return row is not None


@app.get("/", name="index")
async def index(request: Request):
    if request.state.user:
        return redirect_to(request, "dashboard")
    return redirect_to(request, "login")


@app.api_route("/register", methods=["GET", "POST"], name="register")
async def register(request: Request):
    if request.state.user:
        return redirect_to(request, "dashboard")
    values = {}
    if request.method == "POST":
        form = await request.form()
        values = dict(form)
        name = str(form.get("student_name", "")).strip()
        email = str(form.get("email", "")).strip().lower()
        phone = str(form.get("phone_number", "")).strip()
        password = str(form.get("password", ""))
        error = None
        if not name:
            error = "Enter your name."
        elif "@" not in email or "." not in email:
            error = "Enter a valid email address."
        elif not valid_phone(phone):
            error = "Enter a valid 10-digit contact number."
        elif len(password) < 6:
            error = "Password must be at least 6 characters."
        elif query(request.state.db, "SELECT 1 FROM students WHERE email = ?", (email,), one=True):
            error = "An account with this email already exists."
        if error:
            flash(request, error, "error")
        else:
            db = request.state.db
            db.execute(
                "INSERT INTO students (student_name, email, password_hash, phone_number) VALUES (?, ?, ?, ?)",
                (name, email, hash_password(password), phone),
            )
            db.commit()
            flash(request, "Registration successful. Please log in.", "success")
            return redirect_to(request, "login")
    return render(request, "register.html", {"values": values})


@app.api_route("/login", methods=["GET", "POST"], name="login")
async def login(request: Request):
    if request.state.user:
        return redirect_to(request, "dashboard")
    if request.method == "POST":
        form = await request.form()
        email = str(form.get("email", "")).strip().lower()
        password = str(form.get("password", ""))
        student = query(request.state.db, "SELECT * FROM students WHERE email = ?", (email,), one=True)
        if student and verify_password(student["password_hash"], password):
            request.session.clear()
            request.session["student_id"] = student["student_id"]
            return redirect_to(request, "dashboard")
        flash(request, "Invalid email or password.", "error")
    return render(request, "login.html")


@app.get("/logout", name="logout")
async def logout(request: Request):
    request.session.clear()
    flash(request, "You have been logged out.", "success")
    return redirect_to(request, "login")


@app.get("/dashboard", name="dashboard")
async def dashboard(request: Request):
    if redir := require_login(request):
        return redir
    db = request.state.db
    uid = request.state.user["student_id"]
    stats = {
        "pending": query(db, "SELECT COUNT(*) AS c FROM requests WHERE owner_id = ? AND request_status = 'Pending'", (uid,), one=True)["c"],
        "listings": query(db, "SELECT COUNT(*) AS c FROM items WHERE owner_id = ?", (uid,), one=True)["c"],
        "transactions": query(
            db,
            """SELECT COUNT(*) AS c FROM transactions t JOIN requests r ON r.request_id = t.request_id
            WHERE r.requester_id = ? OR r.owner_id = ?""",
            (uid, uid),
            one=True,
        )["c"],
    }
    return render(request, "dashboard.html", {"stats": stats})


@app.api_route("/items/add", methods=["GET", "POST"], name="add_item")
async def add_item(request: Request):
    if redir := require_login(request):
        return redir
    if request.method == "POST":
        form = await request.form()
        data, error = parse_item_form(form)
        image = None
        if not error:
            try:
                upload = form.get("image")
                image = await save_image(upload)
            except ValueError:
                error = "Upload a PNG, JPG, GIF or WEBP image (max 5 MB)."
        if error:
            flash(request, error, "error")
            return render(
                request,
                "add_item.html",
                {"item": None, "values": dict(form), "categories": CATEGORIES, "periods": PERIODS},
            )
        data["owner_id"] = request.state.user["student_id"]
        data["image"] = image
        db = request.state.db
        db.execute(
            """INSERT INTO items (owner_id, item_name, category, image, exchange_type, rental_amount, rental_period, expected_exchange, contact_number)
            VALUES (:owner_id, :item_name, :category, :image, :exchange_type, :rental_amount, :rental_period, :expected_exchange, :contact_number)""",
            data,
        )
        db.commit()
        flash(request, "Item listed successfully.", "success")
        return redirect_to(request, "my_listings")
    values = {"contact_number": request.state.user["phone_number"]}
    return render(
        request,
        "add_item.html",
        {"item": None, "values": values, "categories": CATEGORIES, "periods": PERIODS},
    )


@app.api_route("/items/{item_id}/edit", methods=["GET", "POST"], name="edit_item")
async def edit_item(request: Request, item_id: int):
    if redir := require_login(request):
        return redir
    db = request.state.db
    item = query(
        db,
        "SELECT * FROM items WHERE item_id = ? AND owner_id = ?",
        (item_id, request.state.user["student_id"]),
        one=True,
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Item not found")
    if request.method == "POST":
        form = await request.form()
        data, error = parse_item_form(form)
        image = item["image"]
        if not error:
            try:
                upload = form.get("image")
                new_image = await save_image(upload)
                if new_image:
                    remove_image(image)
                    image = new_image
            except ValueError:
                error = "Upload a PNG, JPG, GIF or WEBP image (max 5 MB)."
        if error:
            flash(request, error, "error")
            return render(
                request,
                "add_item.html",
                {"item": item, "values": dict(form), "categories": CATEGORIES, "periods": PERIODS},
            )
        data["image"] = image
        data["item_id"] = item_id
        db.execute(
            """UPDATE items SET item_name = :item_name, category = :category, image = :image, exchange_type = :exchange_type,
            rental_amount = :rental_amount, rental_period = :rental_period, expected_exchange = :expected_exchange,
            contact_number = :contact_number WHERE item_id = :item_id""",
            data,
        )
        db.commit()
        flash(request, "Listing updated.", "success")
        return redirect_to(request, "my_listings")
    return render(
        request,
        "add_item.html",
        {"item": item, "values": dict(item), "categories": CATEGORIES, "periods": PERIODS},
    )


@app.get("/search", name="search_item")
async def search_item(request: Request, q: str = ""):
    if redir := require_login(request):
        return redir
    q = q.strip()
    items = query(
        request.state.db,
        """SELECT i.*, s.student_name AS owner_name,
        (SELECT r.request_status FROM requests r
         WHERE r.item_id = i.item_id AND r.requester_id = ? AND r.request_status IN ('Pending', 'Accepted')) AS my_request
        FROM items i JOIN students s ON s.student_id = i.owner_id
        WHERE i.availability = 'Available' AND LOWER(i.item_name) LIKE ?
        ORDER BY i.item_id DESC""",
        (request.state.user["student_id"], f"%{q.lower()}%"),
    )
    return render(request, "search_item.html", {"items": items, "q": q})


@app.get("/items/{item_id}", name="item_details")
async def item_details(request: Request, item_id: int):
    if redir := require_login(request):
        return redir
    db = request.state.db
    item = query(
        db,
        "SELECT i.*, s.student_name AS owner_name FROM items i JOIN students s ON s.student_id = i.owner_id WHERE i.item_id = ?",
        (item_id,),
        one=True,
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Item not found")
    active = query(
        db,
        "SELECT * FROM requests WHERE item_id = ? AND requester_id = ? AND request_status IN ('Pending', 'Accepted')",
        (item_id, request.state.user["student_id"]),
        one=True,
    )
    is_owner = item["owner_id"] == request.state.user["student_id"]
    show_contact = is_owner or active is not None
    return render(
        request,
        "item_details.html",
        {"item": item, "active": active, "is_owner": is_owner, "show_contact": show_contact},
    )


@app.post("/items/{item_id}/request", name="request_item")
async def request_item(request: Request, item_id: int):
    if redir := require_login(request):
        return redir
    db = request.state.db
    item = query(db, "SELECT * FROM items WHERE item_id = ?", (item_id,), one=True)
    if item is None or item["availability"] != "Available":
        flash(request, "Item not available.", "error")
        return redirect_to(request, "search_item")
    if item["owner_id"] == request.state.user["student_id"]:
        flash(request, "You cannot request your own item.", "error")
        return redirect_to(request, "item_details", item_id=item_id)
    existing = query(
        db,
        "SELECT 1 FROM requests WHERE item_id = ? AND requester_id = ? AND request_status IN ('Pending', 'Accepted')",
        (item_id, request.state.user["student_id"]),
        one=True,
    )
    if existing:
        flash(request, "You have already requested this item.", "error")
        return redirect_to(request, "item_details", item_id=item_id)
    db.execute(
        "INSERT INTO requests (item_id, requester_id, owner_id) VALUES (?, ?, ?)",
        (item_id, request.state.user["student_id"], item["owner_id"]),
    )
    db.commit()
    flash(request, "Request sent. The owner's contact number is now visible.", "success")
    return redirect_to(request, "item_details", item_id=item_id)


@app.get("/requests", name="requests_page")
async def requests_page(request: Request):
    if redir := require_login(request):
        return redir
    db = request.state.db
    uid = request.state.user["student_id"]
    incoming = query(
        db,
        """SELECT r.*, i.item_name, i.exchange_type, i.rental_amount, i.rental_period, i.expected_exchange,
        s.student_name AS requester_name, s.phone_number AS requester_phone
        FROM requests r
        JOIN items i ON i.item_id = r.item_id
        JOIN students s ON s.student_id = r.requester_id
        WHERE r.owner_id = ? ORDER BY r.request_id DESC""",
        (uid,),
    )
    outgoing = query(
        db,
        """SELECT r.*, i.item_name, i.exchange_type, i.rental_amount, i.rental_period, i.expected_exchange,
        i.availability, i.contact_number, s.student_name AS owner_name,
        EXISTS (SELECT 1 FROM transactions t WHERE t.request_id = r.request_id
                AND t.transaction_status IN ('Confirmed', 'Completed')) AS has_tx
        FROM requests r
        JOIN items i ON i.item_id = r.item_id
        JOIN students s ON s.student_id = r.owner_id
        WHERE r.requester_id = ? ORDER BY r.request_id DESC""",
        (uid,),
    )
    return render(request, "requests.html", {"incoming": incoming, "outgoing": outgoing})


@app.post("/requests/{request_id}/{action}", name="respond_request")
async def respond_request(request: Request, request_id: int, action: str):
    if redir := require_login(request):
        return redir
    if action not in ("accept", "reject"):
        raise HTTPException(status_code=404, detail="Action not found")
    db = request.state.db
    req = query(
        db,
        "SELECT r.*, i.availability FROM requests r JOIN items i ON i.item_id = r.item_id WHERE r.request_id = ? AND r.owner_id = ?",
        (request_id, request.state.user["student_id"]),
        one=True,
    )
    if req is None:
        raise HTTPException(status_code=404, detail="Request not found")
    if req["request_status"] != "Pending":
        flash(request, "This request has already been answered.", "error")
        return redirect_to(request, "requests_page")
    if action == "accept" and req["availability"] != "Available":
        flash(request, "Item is currently unavailable.", "error")
        return redirect_to(request, "requests_page")
    status = "Accepted" if action == "accept" else "Rejected"
    db.execute("UPDATE requests SET request_status = ? WHERE request_id = ?", (status, request_id))
    db.commit()
    flash(request, f"Request {status.lower()}.", "success")
    return redirect_to(request, "requests_page")


@app.api_route("/payment/{request_id}", methods=["GET", "POST"], name="payment")
async def payment(request: Request, request_id: int):
    if redir := require_login(request):
        return redir
    db = request.state.db
    req = get_checkout_request(db, request.state.user["student_id"], request_id)
    if req is None or req["exchange_type"] != "Rental":
        flash(request, "This request is not ready for payment.", "error")
        return redirect_to(request, "requests_page")
    if request.method == "POST":
        form = await request.form()
        try:
            duration = int(form.get("duration", "1"))
        except ValueError:
            duration = 0
        if duration < 1 or duration > 365:
            flash(request, "Enter a valid duration.", "error")
            return redirect_to(request, "payment", request_id=request_id)
        rental_total = req["rental_amount"] * duration
        if form.get("outcome") == "failure":
            payment_status, transaction_status = "Failed", "Cancelled"
        else:
            payment_status, transaction_status = "Successful", "Confirmed"
        record_transaction(
            db,
            req,
            rental_total,
            CONVENIENCE_FEE,
            "Rental",
            f"{duration} {req['rental_period']}(s)",
            payment_status,
            transaction_status,
        )
        if payment_status == "Successful":
            flash(request, "Payment successful. Your receipt is listed below.", "success")
        else:
            flash(request, "Payment failed. You can try again from your requests.", "error")
        return redirect_to(request, "transactions")
    return render(request, "payment.html", {"req": req, "fee": CONVENIENCE_FEE})


@app.post("/confirm/{request_id}", name="confirm_exchange")
async def confirm_exchange(request: Request, request_id: int):
    if redir := require_login(request):
        return redir
    db = request.state.db
    req = get_checkout_request(db, request.state.user["student_id"], request_id)
    if req is None or req["exchange_type"] == "Rental":
        flash(request, "This request cannot be confirmed.", "error")
        return redirect_to(request, "requests_page")
    record_transaction(db, req, 0, 0, req["exchange_type"], "As agreed", "Not Applicable", "Confirmed")
    flash(request, "Exchange confirmed.", "success")
    return redirect_to(request, "transactions")


@app.get("/transactions", name="transactions")
async def transactions(request: Request):
    if redir := require_login(request):
        return redir
    uid = request.state.user["student_id"]
    rows = query(
        request.state.db,
        """SELECT t.*, i.item_name, r.requester_id, r.owner_id,
        rq.student_name AS requester_name, ow.student_name AS owner_name
        FROM transactions t
        JOIN requests r ON r.request_id = t.request_id
        JOIN items i ON i.item_id = r.item_id
        JOIN students rq ON rq.student_id = r.requester_id
        JOIN students ow ON ow.student_id = r.owner_id
        WHERE r.requester_id = ? OR r.owner_id = ?
        ORDER BY t.transaction_id DESC""",
        (uid, uid),
    )
    return render(request, "transactions.html", {"rows": rows})


@app.post("/transactions/{transaction_id}/complete", name="complete_transaction")
async def complete_transaction(request: Request, transaction_id: int):
    if redir := require_login(request):
        return redir
    db = request.state.db
    row = query(
        db,
        """SELECT t.transaction_id, t.transaction_status, r.request_id, r.item_id
        FROM transactions t JOIN requests r ON r.request_id = t.request_id
        WHERE t.transaction_id = ? AND r.owner_id = ?""",
        (transaction_id, request.state.user["student_id"]),
        one=True,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Transaction not found")
    if row["transaction_status"] != "Confirmed":
        flash(request, "This transaction cannot be completed.", "error")
        return redirect_to(request, "transactions")
    db.execute("UPDATE transactions SET transaction_status = 'Completed' WHERE transaction_id = ?", (transaction_id,))
    db.execute("UPDATE items SET availability = 'Available' WHERE item_id = ?", (row["item_id"],))
    db.execute("UPDATE requests SET request_status = 'Completed' WHERE request_id = ?", (row["request_id"],))
    db.commit()
    flash(request, "Item marked as returned and available again.", "success")
    return redirect_to(request, "transactions")


@app.get("/listings", name="my_listings")
async def my_listings(request: Request):
    if redir := require_login(request):
        return redir
    items = query(
        request.state.db,
        "SELECT * FROM items WHERE owner_id = ? ORDER BY item_id DESC",
        (request.state.user["student_id"],),
    )
    return render(request, "my_listings.html", {"items": items})


@app.post("/listings/{item_id}/toggle", name="toggle_listing")
async def toggle_listing(request: Request, item_id: int):
    if redir := require_login(request):
        return redir
    db = request.state.db
    item = query(
        db,
        "SELECT * FROM items WHERE item_id = ? AND owner_id = ?",
        (item_id, request.state.user["student_id"]),
        one=True,
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Item not found")
    if has_active_transaction(db, item_id, ["Confirmed"]):
        flash(request, "This item is currently borrowed. Mark it returned from Transactions.", "error")
        return redirect_to(request, "my_listings")
    new_state = "Unavailable" if item["availability"] == "Available" else "Available"
    db.execute("UPDATE items SET availability = ? WHERE item_id = ?", (new_state, item_id))
    db.commit()
    flash(request, f"Listing marked {new_state.lower()}.", "success")
    return redirect_to(request, "my_listings")


@app.post("/listings/{item_id}/delete", name="delete_listing")
async def delete_listing(request: Request, item_id: int):
    if redir := require_login(request):
        return redir
    db = request.state.db
    item = query(
        db,
        "SELECT * FROM items WHERE item_id = ? AND owner_id = ?",
        (item_id, request.state.user["student_id"]),
        one=True,
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Item not found")
    if has_active_transaction(db, item_id, ["Confirmed", "Completed"]):
        flash(request, "This item has transaction history and cannot be removed. Mark it unavailable instead.", "error")
        return redirect_to(request, "my_listings")
    remove_image(item["image"])
    db.execute("DELETE FROM items WHERE item_id = ?", (item_id,))
    db.commit()
    flash(request, "Listing removed.", "success")
    return redirect_to(request, "my_listings")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)
