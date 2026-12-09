# Core Kit (`core_kit`)

Thư viện nền tảng module dùng chung (Shared Core Library) cho cả hệ thống **Web (FastAPI + Jinja2)** và **Desktop App (PySide6)**.

---

## 1. Cài đặt trực tiếp từ GitHub

Bạn có thể cài đặt toàn bộ hoặc cài theo từng nhóm module (Extras) để tối ưu dung lượng:

```bash
# Cài đặt toàn bộ tính năng
pip install "git+https://github.com/your-username/core_kit.git#egg=core_kit[all]"

# Dự án Web (FastAPI) chỉ cần: Cấu hình, Database, Xác thực (đăng nhập, Bearer, cookie), Health (/health)
pip install "git+https://github.com/your-username/core_kit.git#egg=core_kit[config,db,auth,web]"

# Dự án Desktop (PySide6) chỉ cần: Client API, Thiết bị in ấn/quét mã, Logger
pip install "git+https://github.com/your-username/core_kit.git#egg=core_kit[client,devices,logger]"
```

Extra cho phần xác thực: `core_kit.auth` cần `auth` (PyJWT, bcrypt); phần nối FastAPI `core_kit.web.auth` / `core_kit.web.login` cần cả `web` và `auth` (`core_kit.web` với router `/health` chỉ cần `web`); `BaseApiClient` của app desktop cần `client`, không cần `auth`. Form đăng nhập web dùng `Form(...)` của FastAPI cần thêm `python-multipart`, app tự khai trong dependency của mình (không extra nào của `core_kit` kéo theo).

App theo chuẩn dự án (dùng `uv`) ghim `core_kit` theo tag `core_kit-vX.Y.Z` trong `pyproject.toml` của app:

```toml
[project]
dependencies = ["core-kit[config,db,auth,web]"]

[dependency-groups]
dev = ["core-kit[build]"]          # CLI corekit build/release (Nuitka), không gom vào exe

[tool.uv.sources]
core-kit = { git = "https://github.com/vanvinh1204/code_design_python.git", tag = "core_kit-v0.9.0" }
```

Tag của thư viện theo dạng `core_kit-vX.Y.Z` (tag `v0.2.0` cũ vẫn giữ).

Phát hành phiên bản mới bằng `python tools/release.py` (không có cờ, mọi lựa chọn hỏi trong CLI): kiểm git sạch và đúng nhánh `main`, chọn patch/minor/major, ghi version vào `pyproject.toml` + `src/core_kit/__init__.py`, đổi mục `[Unreleased]` trong `CHANGELOG.md` thành `[X.Y.Z] - <ngày>`, chạy pytest (lỗi thì trả file về như cũ), commit `chore(release): bump version to X.Y.Z` + tag `core_kit-vX.Y.Z`, rồi hỏi mới push và tạo GitHub Release (cần `gh`). Chỉ nâng số version không commit: `python tools/bump_version.py patch|minor|major`.

---

## 2. Hướng dẫn sử dụng các Module

### 2.1. Cấu hình (`core_kit.config`)
Đọc biến môi trường từ file `.env` và **tự động giải mã trong suốt** mọi giá trị bắt đầu bằng hoặc chứa token `enc:...` (mật khẩu CSDL, API key...):

```python
from core_kit.config import BaseAppSettings

class AppSettings(BaseAppSettings):
    custom_param: str = "default_value"
    # Nếu file .env có:
    # DB_PASSWORD=enc:gAAAAAB...
    # DATABASE_URL=postgresql://admin:enc:gAAAAAB...@localhost:5432/db
    # Pydantic sẽ tự động giải mã ra chuỗi thuần túy ngay khi nạp cấu hình!

settings = AppSettings()
print(settings.database_url) # Chuỗi đã được giải mã sẵn sàng kết nối CSDL
```

**Giá trị ghi đè cho app desktop** (`resolve_overrides` / `encode_override`): người dùng sửa cấu hình trong cửa sổ Cài đặt, app lưu vào nhóm `config/` của `QSettings` với tên khóa giống hệt tên biến `.env`. Thứ tự ưu tiên: Giá trị ghi đè > `.env` / biến môi trường > mặc định của field. Chỉ field đánh dấu `user_editable` mới nhận ghi đè; bí mật khai báo `SecretStr` và lưu dạng `dpapi:` (xem mục 2.6.2).

```python
from pydantic import Field, SecretStr
from core_kit.config import USER_EDITABLE, BaseAppSettings, encode_override, resolve_overrides

class Settings(BaseAppSettings):
    server_url: str = Field(default="http://localhost:8000", json_schema_extra=USER_EDITABLE)
    login_password: SecretStr | None = Field(default=None, json_schema_extra=USER_EDITABLE)

# Ghi (adapter QSettings): field SecretStr tự mã hóa dpapi:, field thường thành str
qs.setValue("config/LOGIN_PASSWORD", encode_override(Settings, "LOGIN_PASSWORD", "mật khẩu"))

# Đọc (app.py): raw = nhóm config/ đọc thành dict {"SERVER_URL": "...", ...}
result = resolve_overrides(Settings, raw)
for w in result.warnings:          # hàm không tự log; cảnh báo không chứa giá trị
    logger.warning(w)
settings = Settings(**result.values)
result.unreadable_secrets          # tên field có dpapi: hỏng -> UI báo "hãy nhập lại"
```

- Khóa so với field như pydantic-settings so biến môi trường: không phân biệt hoa thường (trừ `case_sensitive=True`), tôn trọng `env_prefix` và `alias` / `validation_alias` (chuỗi, `AliasChoices`, `AliasPath` một cấp). Không hỗ trợ khóa của model lồng (`env_nested_delimiter`).
- Khóa không khớp field hoặc field không `user_editable` → bỏ, cảnh báo. Field `SecretStr` không có tiền tố `dpapi:` → bỏ, cảnh báo; `dpapi:` không giải mã được → bỏ, cảnh báo, tên field vào `unreadable_secrets`. Không tự xóa giá trị hỏng; app luôn khởi động được từ `.env`.
- Cả hai hàm ném `OverrideError` khi lớp có field `user_editable` không có mặc định (dùng `None` nếu chưa có giá trị hợp lý), hoặc có tên giống bí mật mà không phải `SecretStr` (lớp con của `SecretStr` cũng tính là bí mật). Chỉ xét tên field, không xét `env_prefix` hay alias: tách tên theo `_`, giống bí mật khi có một đoạn đúng bằng `secret`, `password`, `token` hoặc `key` (`api_key` bị từ chối; `keyboard_layout`, `hotkey` thì không). `encode_override` cũng ném lỗi với khóa không `user_editable` và với `None` (khôi phục mặc định = xóa khóa khỏi `config/`).
- `is_user_editable(info)` (nhận `FieldInfo`, ví dụ `Settings.model_fields["server_url"]`) cho cửa sổ Cài đặt biết field nào hiển thị để người dùng sửa.
- Hàm thuần, không phụ thuộc PySide6. Test thay DPAPI bằng tham số `decrypt=` / `encrypt=`.

### 2.2. Cơ sở dữ liệu (`core_kit.database`)
Dùng chung cho cả FastAPI và PySide6:
```python
from core_kit.database import CommonModel, DatabaseManager
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import String

# Khởi tạo quản lý DB
db_manager = DatabaseManager("sqlite:///./app.db")

# Định nghĩa bảng
class Product(CommonModel):
    __tablename__ = "products"
    name: Mapped[str] = mapped_column(String(100))

# Tạo bảng tự động (chỉ dùng cho test nhanh)
db_manager.create_tables(CommonModel.metadata)

# Hoặc Quản lý Migration tự động (Alembic):
# 1. Khởi tạo template cấu hình migration:
#    init_migration_scaffold(project_dir=".", script_location="migrations")
# 2. Tự động upgrade schema lên phiên bản mới nhất khi khởi động app:
db_manager.migrate(script_location="migrations")

# Sử dụng phiên làm việc (Session):
# 1. Dùng trong PySide6 (Context Manager):
with db_manager.session_scope() as session:
    product = Product(name="Mặt hàng A")
    session.add(product)

# 2. Dùng trong FastAPI (Dependency Injection):
# @app.get("/products")
# def get_products(db = Depends(db_manager.get_db)):
#     return db.query(Product).all()
```

#### App nhiều luồng dùng `Connection`, không ORM

`DatabaseManager` nhận chuỗi URL hoặc `sqlalchemy.engine.URL` ghép trong bộ nhớ (`str`/`repr` của nó che mật khẩu, nên không phải ghép thành chuỗi có mật khẩu). Ba tham số chỉ-từ-khóa của nhóm kết nối: `pool_size`, `max_overflow`, `pool_timeout` (số giây một lời gọi chờ kết nối rảnh trước khi nhận `sqlalchemy.exc.TimeoutError`); bỏ trống thì giữ mặc định của SQLAlchemy (5, 10, 30 giây). `pool_pre_ping` mặc định bật: kết nối chết (PostgreSQL khởi động lại, mạng chập chờn) được thay trước khi cho mượn.

```python
from sqlalchemy import text
from sqlalchemy.engine import URL
from core_kit.database import DatabaseManager

url = URL.create("postgresql+psycopg", username=user, password=password, host=host, port=5432,
                 database=name, query={"connect_timeout": "5"})   # thời gian chờ kết nối của libpq
db = DatabaseManager(url, pool_size=4, max_overflow=4, pool_timeout=5)

# Mỗi lần gọi mượn một kết nối, chạy một câu lệnh, commit hoặc không, rồi trả về nhóm.
# Trả về mà chưa commit thì giao dịch được rollback: kết nối trong nhóm không còn giao dịch mở.
with db.engine.connect() as conn:
    rows = conn.execute(text("SELECT id FROM item WHERE name = :name"), {"name": name}).all()
    conn.commit()            # chỉ khi câu lệnh có ghi

# Người dùng đổi thiết lập kết nối: đóng nhóm cũ rồi tạo manager mới.
db.engine.dispose()
db = DatabaseManager(new_url, pool_size=4, max_overflow=4, pool_timeout=5)
```

`db.engine` an toàn khi nhiều luồng dùng chung. Mật khẩu không vào log (kể cả `echo=True`) hay `repr` của engine/URL; URL sai thì lỗi được ném thành `RedactedDatabaseError` nếu nội dung có mật khẩu. `migrate()` nhận cả hai dạng URL.

#### Bộ migration chạy trên kết nối của app (`MigrationSet`)

Dùng khi app không có model SQLAlchemy, khi DB đang chạy cần đưa vào Alembic, hay khi hai app dùng chung một DB. `MigrationSet` chỉ đọc thư mục `versions/` (không nạp `env.py`, `alembic.ini`, không cần `Base`); mỗi app đặt **Bảng phiên bản** riêng.

```python
from sqlalchemy import create_engine
from core_kit.database import MigrationSet

migrations = MigrationSet("migrations", version_table="alembic_version_invoice")
# "migrations" tương đối: khi đã đóng gói tìm trong Bundle Dir rồi App Dir (cạnh exe), khi dev tìm trong thư mục hiện tại.
# Có thể truyền đường dẫn tuyệt đối, ví dụ app_dir() / "migrations".

engine = create_engine(url)          # url ghép trong bộ nhớ, không ghi log; MigrationSet nhận cả chuỗi URL

# Kiểm tra lúc khởi động: không chạy migration, không ghi gì
status = migrations.status(engine)    # current, head, has_version_table, current_is_known
if status.is_ahead:          ...      # DB do bản app mới hơn nâng cấp
elif status.needs_upgrade:   ...      # yêu cầu chạy cập nhật
migrations.head()                     # phiên bản đích, chỉ đọc file revision

# Cập nhật nhiều bước trong MỘT giao dịch do app mở
with engine.begin() as conn:
    if not status.has_version_table and db_has_business_tables(conn):
        adopt_legacy_schema(conn)     # SQL của app đưa DB cũ về lược đồ gốc
        migrations.stamp(conn, "0001")   # ghi nhận phiên bản, không chạy migration
    migrations.upgrade(conn)          # chạy phần còn thiếu tới head
# lỗi ở bất kỳ bước nào -> rollback toàn bộ (PostgreSQL hỗ trợ DDL trong giao dịch)
```

- `bind` của mọi hàm là `Connection`, `Engine`, chuỗi URL hoặc `sqlalchemy.engine.URL`. `Connection` đang trong giao dịch: nhập vào giao dịch đó, không commit. Không có giao dịch: `upgrade` / `stamp` tự mở và commit.
- Mật khẩu DB không xuất hiện trong log hay thông điệp lỗi: lỗi nào có nội dung chứa mật khẩu được ném thành `RedactedDatabaseError` (đã che). Cần ghi chuỗi kết nối thì dùng `mask_database_url(url)`.
- Thư mục migration của app đóng gói phải mang theo file `.py` của `versions/`.


### 2.3. Thiết bị in ấn mạng (`core_kit.devices`)

#### 2.3.1. Máy in tem mã vạch TSPL
```python
from core_kit.devices import TSPLBuilder, TSPLNetworkPrinter

# Tạo mẫu in tem mã vạch
builder = TSPLBuilder(width_mm=80, height_mm=50)
builder.text(x=20, y=20, content="TEN SAN PHAM", x_multi=2, y_multi=2)
builder.barcode(x=20, y=80, code="SP12345678", height=60)
builder.dmatrix(x=350, y=80, content="DATA-MATRIX-CODE", size=8)
tspl_commands = builder.print(copies=1)

# Gửi in qua mạng LAN tới IP máy in
printer = TSPLNetworkPrinter(host="192.168.1.200", port=9100)
printer.send_raw(tspl_commands)
```

#### 2.3.2. Máy in laser mạng PCL XL (PCL 6) Raster & PJL (Printer Family Lexmark, Brother — đã kiểm chứng)
Hỗ trợ in trực tiếp qua RAW TCP Socket (cổng 9100) không cần driver hệ điều hành. Khổ giấy (kể cả khổ tem tùy chỉnh) luôn được khai báo qua `CustomMediaSize` của PCL XL, nên không phụ thuộc cấu hình khổ giấy của khay trên máy in:
```python
from PIL import Image
from core_kit.devices import PCLXLRasterBuilder, PCLNetworkPrinter

# 1. Khởi tạo builder cho khổ tem decal 102 x 148 mm.
#    tray là tên MEDIASOURCE PJL của chính máy in (vd. 4620 SDW: "TRAY2", 4020SD: "TRAY1");
#    bỏ trống (None) để máy in dùng khay mặc định.
builder = PCLXLRasterBuilder(
    paper_size="CUSTOM",
    width_mm=102.0,
    height_mm=148.0,
    tray="TRAY2",
    dpi=300,
    job_name="SHIPPING_LABEL",
)

# 2. Thêm trang in: xoay, căn giữa; scale/shift chỉ dùng khi cần tinh chỉnh theo máy in
label_image = Image.open("label_artwork.png")
builder.add_page(image=label_image, rotate=90, auto_center=True)
payload = builder.build()

# 3. Kết nối máy in qua mạng, kiểm tra trạng thái phần cứng và gửi lệnh
printer = PCLNetworkPrinter(host="192.168.1.220", port=9100, timeout=5.0)

# Truy vấn trạng thái máy in (kẹt giấy, hết giấy, sẵn sàng)
status = printer.get_status()
print(f"Trạng thái LCD: {status.display} | Sẵn sàng: {status.is_ready}")

if status.is_ready:
    success = printer.send(payload, verify_ready=True)
    if success:
        print("Đã gửi lệnh in laser PCL XL thành công!")
else:
    print(f"Không thể in vì máy in đang báo: {status.display}")
```

### 2.4. Đọc máy quét mã vạch qua COM/Serial (`core_kit.devices`)
```python
from core_kit.devices import SerialScannerReader

def on_scan(barcode: str):
    print(f"Mã quét được: {barcode}")

scanner = SerialScannerReader(port="COM3", baudrate=9600)
scanner.start_listening(on_barcode_scanned=on_scan)

# Khi tắt app:
# scanner.stop_listening()
```

### 2.5. HTTP Client cho Desktop App (`core_kit.api_client`)

Cần extra `client` (`httpx`). `BaseApiClient` giữ **Phiên đăng nhập** (Access Token và `expires_at`) trong bộ nhớ, tự gắn header `Authorization: Bearer` và là chỗ duy nhất biết phiên đã kết thúc:

```python
from core_kit.api_client import BaseApiClient, SessionEndReason, UnauthorizedError

def on_session_end(reason: SessionEndReason) -> None:
    # Gọi đúng một lần mỗi phiên, từ luồng đang gửi request: app PySide6 emit signal
    # để quay về màn hình đăng nhập.
    session_ended.emit(reason.value)

client = BaseApiClient(base_url="http://localhost:8000", on_session_end=on_session_end)

# Đăng nhập (response đăng nhập chuẩn, xem mục 2.7.3) rồi lưu phiên
data = client.post("/api/v1/auth/login", {"username": username, "password": password})
client.set_session(data["access_token"], data["expires_at"])

try:
    products = client.get("/api/v1/products")
except UnauthorizedError as exc:
    ...  # exc.reason: EXPIRED hoặc REJECTED; phiên đã bị xóa, on_session_end đã được gọi

client.clear_session()  # người dùng bấm Đăng xuất (không gọi on_session_end)
```

- `set_session(token, expires_at)` nhận datetime có múi giờ hoặc chuỗi ISO 8601 (nhận hậu tố `Z`, đúng field `expires_at` của response đăng nhập); datetime naive ném `ValueError`. Thuộc tính `token`, `expires_at` đọc được.
- Tới `expires_at` theo đồng hồ của client: không gửi request, xóa phiên, gọi `on_session_end(SessionEndReason.EXPIRED)`, ném `UnauthorizedError` (`response` là `None`).
- Server trả 401 cho request có kèm token: xóa phiên, gọi `on_session_end(SessionEndReason.REJECTED)`, ném `UnauthorizedError` (`response` là response 401). Nhiều request cùng nhận 401 chỉ gọi callback một lần; 401 của token cũ về muộn không xóa phiên mới.
- 401 của request không kèm token (lời gọi đăng nhập sai), 429 (Khóa đăng nhập tạm), 403, 5xx vẫn ném `httpx.HTTPStatusError` như trước.
- Client không tự gửi lại request, không giữ mật khẩu, không phụ thuộc Qt hay `core_kit.auth`. Tham số chỉ-từ-khóa `clock` (đồng hồ, mặc định giờ UTC hệ thống) và `transport` (transport `httpx` thay thế) dùng cho test.
- **Ngừng khuyến nghị:** `set_token(token)` và gán `client.token = "..."` vẫn chạy nhưng ném `DeprecationWarning`; phiên đặt kiểu này không có `expires_at` nên chỉ kết thúc khi nhận 401. Dùng `set_session`. `clear_token()` và `client.token = None` là bí danh của `clear_session()`.

### 2.6. Xác thực & Tiện ích (`core_kit.auth`, `core_kit.utils`)

#### 2.6.1. Xác thực (`core_kit.auth`)

Cần extra `auth` (PyJWT, bcrypt). Phần thuần, không import FastAPI, dùng được ở server lẫn script. Phần nối FastAPI (người dùng hiện tại, cookie, router đăng nhập) ở mục 2.7.

**Khóa ký và `AuthManager`.** `AuthManager` phát và kiểm Access Token bằng **Khóa ký** (`SECRET_KEY`). Khóa được kiểm ngay lúc khởi tạo, nên app thiếu hoặc đặt sai khóa không khởi động được:

```bash
# Sinh Khóa ký rồi đặt vào SECRET_KEY trong .env (mã hóa enc: như mục 2.8 vẫn dùng được)
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

```ini
# .env
SECRET_KEY=<chuỗi vừa sinh>
# Thời hạn Access Token: 1 tới 1440 phút, mặc định 720 (12 giờ)
ACCESS_TOKEN_EXPIRE_MINUTES=720
# true khi web chạy sau HTTPS (mục 2.7.2)
COOKIE_SECURE=false
```

- Khóa trống / `None`, không phải chuỗi, ngắn hơn 32 ký tự (không tính khoảng trắng hai đầu) hoặc là giá trị mẫu đã biết (`change-me`, `changeme`, `replace-with-strong-secret`, ...; không phân biệt hoa thường) → `AuthConfigError` nêu lý do và lệnh sinh khóa, không in giá trị khóa. Nhận cả `SecretStr`.
- `BaseAppSettings.secret_key` không có mặc định; `AuthManager.from_settings(settings)` đọc `secret_key` và `access_token_expire_minutes`, không có giá trị dự phòng (thiếu field cũng ném `AuthConfigError`).
- Thuật toán cố định HS256, không cấu hình được. Đổi Khóa ký làm mọi Access Token đang dùng mất hiệu lực.

```python
from core_kit.auth import AuthManager, InvalidTokenError, IssuedToken

manager = AuthManager.from_settings(settings)       # hoặc AuthManager(key, expire_minutes=720)

issued: IssuedToken = manager.issue_token(user.id)  # sub = str(user.id)
issued.token                                        # chuỗi JWT gửi cho client
issued.expires_at                                   # datetime UTC, khớp claim exp

try:
    sub = manager.verify_token(token)               # "42": giá trị sub (chuỗi)
except InvalidTokenError as exc:
    exc.reason                                      # TokenErrorReason: missing, invalid, expired,
                                                    # wrong_type, missing_claim (chỉ để ghi log)
```

- Access Token chứa đúng bốn claim `sub` (khóa chính người dùng, dạng chuỗi), `exp`, `iat`, `typ=access`. Không nhúng quyền hay thông tin người dùng: server nạp lại người dùng mỗi request qua Hàm nạp người dùng (mục 2.7.2).
- `verify_token` trả `sub` hoặc ném `InvalidTokenError`, không bao giờ trả `None`. Token ký thuật toán khác (HS512, `none`) bị từ chối.
- Tham số chỉ-từ-khóa `clock` (hàm trả `datetime`) tiêm đồng hồ cho test; cùng đồng hồ dùng để phát và kiểm hết hạn. `manager.now()` trả giờ theo đồng hồ đó, ví dụ thời gian còn lại của token là `issued.expires_at - manager.now()`.

**Mật khẩu.** Chính sách: tối thiểu 8 ký tự (`MIN_PASSWORD_LENGTH`), tối đa 72 byte UTF-8 (`MAX_PASSWORD_BYTES`, giới hạn của bcrypt; chữ có dấu tiếng Việt chiếm 2-3 byte).

```python
from core_kit.auth import (
    PasswordPolicyError, dummy_verify, hash_password, validate_password, verify_password,
)

# Màn hình đặt / đổi mật khẩu
try:
    validate_password(new_password)
except PasswordPolicyError as exc:
    show_error(str(exc))                  # thông điệp tiếng Việt, không chứa mật khẩu
else:
    user.password_hash = hash_password(new_password)

# Hàm kiểm thông tin đăng nhập của app
def check_credentials(username: str, password: str) -> User | None:
    user = find_user_by_username(username)
    if user is None:
        dummy_verify(password)            # thời gian phản hồi gần bằng trường hợp sai mật khẩu
        return None
    if not user.is_active or not verify_password(password, user.password_hash):
        return None
    return user
```

- `hash_password` ném `PasswordPolicyError` khi dài hơn 72 byte (không cắt bớt âm thầm), không kiểm độ dài tối thiểu: gọi `validate_password` trước khi băm mật khẩu người dùng vừa đặt.
- `verify_password` không bao giờ ném lỗi: mật khẩu quá dài hoặc chuỗi băm hỏng đều trả `False`.

**Khóa đăng nhập tạm (`LoginThrottle`).** Sau 5 lần sai liên tiếp một username bị từ chối đăng nhập 300 giây. Mọi đường đăng nhập nhận lượt qua context manager `attempt`, để kiểm khóa và giữ chỗ là một thao tác nguyên tử:

```python
from core_kit.auth import LoginThrottle

throttle = LoginThrottle()   # max_failures=5, lockout_seconds=300; tạo một lần, dùng chung

with throttle.attempt(username) as attempt:
    if not attempt.admitted:
        ...                  # 429 / báo khóa, header Retry-After = attempt.retry_after (giây)
    user = check_credentials(username, password)
    if user is None:
        attempt.record_failure()
        ...                  # 401 / báo sai
    else:
        attempt.record_success()
```

- Lượt được nhận kết thúc bằng `record_failure()` hoặc `record_success()` đúng một lần; ra khỏi khối `with` mà chưa kết thúc (ví dụ `check_credentials` ném lỗi) thì chỗ được trả lại, không tính là lần sai. Nhờ vậy dù bao nhiêu request song song, một username không bị kiểm quá `max_failures` lần trước khi khóa (lượt vượt quá nhận `retry_after = 1`).
- Không ghép `throttle.retry_after(username)` với `throttle.record_failure(username)` cho đường đăng nhập: hai lời gọi rời không nguyên tử. `retry_after` chỉ để đọc trạng thái.
- Username chuẩn hóa (bỏ khoảng trắng hai đầu, không phân biệt hoa thường); username không tồn tại cũng được đếm. Lần sai trong lúc khóa không kéo dài khóa, lần đúng trong lúc khóa không mở khóa.
- Trạng thái nằm trong bộ nhớ một tiến trình (chạy nhiều worker thì mỗi worker đếm riêng). Router API (`make_auth_router`) và form đăng nhập web của app phải dùng chung một `LoginThrottle` (mục 2.7.4).

#### 2.6.2. Tiện ích (`core_kit.utils`)

```python
from core_kit.utils import format_vn_datetime, now_utc, generate_short_id

order_code = f"ORD-{generate_short_id(6)}"
time_str = format_vn_datetime(now_utc())
```

Thư mục gốc của app (`core_kit.utils`), dùng thay cho `__file__` vì bản onefile chạy từ thư mục giải nén tạm:

```python
from core_kit.utils import app_dir, bundle_dir, data_dir

env_file = app_dir() / ".env"          # App Dir: nơi cài — .env, models/, các mục copy của corekit build
model = bundle_dir() / "assets" / "x"  # Bundle Dir: dữ liệu chỉ đọc gom kèm (datas)
db_file = data_dir() / "app.sqlite"    # Data Dir: dữ liệu sinh lúc chạy — logs/, SQLite, upload...
```

`data_dir()` trả về biến môi trường `DATA_DIR` nếu được đặt (tự tạo thư mục nếu chưa có), không thì bằng `app_dir()`. Nhờ vậy chạy dev (`uv run main.py`), chạy exe tay hay chạy dưới Windows service (NSSM đặt `DATA_DIR=%ProgramData%\<service>`) đều một đường code. `setup_logger` của `core_kit.logger` mặc định ghi vào `data_dir() / "logs"`; truyền đường dẫn tuyệt đối thì giữ nguyên. Exe không console (PyInstaller windowed, Nuitka `--windows-console-mode=disable`) không có `sys.stdout`: `setup_logger` khi đó chỉ ghi file, không thêm đầu ghi console.

Mã hóa bí mật người dùng nhập bằng Windows DPAPI (`core_kit.utils`), dùng cho bí mật lưu trong `QSettings` của app desktop:

```python
from core_kit.utils import DpapiError, dpapi_decrypt, dpapi_encrypt, is_dpapi

stored = dpapi_encrypt("mật khẩu")   # -> "dpapi:AQAAANCMnd8B..."
assert is_dpapi(stored)

try:
    password = dpapi_decrypt(stored)
except DpapiError:
    password = None  # khác user/máy, cài lại Windows, sửa tay: rơi về .env và nhắc nhập lại
```

Giá trị `dpapi:` mã hóa bằng DPAPI phạm vi CurrentUser, chỉ đúng user Windows đó trên đúng máy đó giải được (khác `enc:` của mục 2.8 vốn giải được trên mọi máy). Gọi `crypt32.dll` qua `ctypes`, không thêm phụ thuộc. Mọi lỗi (tiền tố sai, base64 hỏng, DPAPI từ chối) đều là `DpapiError` với thông điệp không chứa giá trị. Module import được trên mọi nền; gọi ngoài Windows thì ném `DpapiError` ngay lúc gọi.

### 2.7. App server FastAPI (`core_kit.web`)

#### 2.7.1. Router GET /health

Cần extra `web` (`fastapi`). `make_health_router(version)` trả về `APIRouter` có `GET /health` → `200 {"status": "ok", "version": "<version>"}`; đây là hợp đồng mà công cụ vận hành (`nssm_manager`) gọi để biết web còn trả lời và đang chạy bản nào. Router không tự gắn vào app, không kiểm tra DB hay dịch vụ phụ thuộc và không cần xác thực — app gắn một dòng trong `entrypoints/api/`:

```python
from fastapi import FastAPI
from core_kit.web import make_health_router

from myapp import __version__   # đúng version của app ([project].version lúc build)

app = FastAPI()
app.include_router(make_health_router(__version__))
```

#### 2.7.2. Xác thực: người dùng hiện tại, 401 / 403, cookie (`core_kit.web.auth`)

Cần extra `web` và `auth`; thiếu extra nào thì `import core_kit.web.auth` ném `ImportError` nêu `core_kit[web]` hoặc `core_kit[auth]` (router `/health` ở mục 2.7.1 vẫn chạy khi không có `auth`).

`WebAuth(manager, load_user, *, cookie_secure=False, cache_seconds=0, clock=time.monotonic)` là đối tượng xác thực của app, tạo một lần lúc khởi động:

- `manager`: `AuthManager` (mục 2.6.1). Đọc lại qua `web_auth.manager`, ví dụ để phát token ở form đăng nhập web.
- `load_user`: **Hàm nạp người dùng** do app viết, nhận `sub` (chuỗi) và trả người dùng còn hiệu lực, hoặc `None` khi không tồn tại hay bị khóa (`is_active` false). Đồng bộ (chạy trong threadpool) hoặc `async`. Route nhận nguyên đối tượng nó trả ra; `core_kit` không soi vào. Server không giữ trạng thái phiên: mỗi request đều gọi hàm này, nên người dùng bị khóa mất quyền ở request kế tiếp.
- `cookie_secure`: cờ `Secure` của cookie `access_token`; truyền `settings.cookie_secure` (`COOKIE_SECURE=true` khi web chạy sau HTTPS).
- `cache_seconds`: nhớ tạm kết quả khác `None` của Hàm nạp người dùng theo `sub`, 0 tới 60 giây (ngoài khoảng ném `AuthConfigError`), tính từ lúc bắt đầu gọi hàm. Mặc định 0 = không nhớ. Đặt lớn hơn 0 thì người dùng bị khóa còn dùng được tối đa chừng ấy giây.

Lấy người dùng hiện tại bằng dependency:

| Dependency | Đọc token từ | Dùng cho | Lỗi xác thực |
|---|---|---|---|
| `Depends(web_auth.bearer_user)` | chỉ header `Authorization: Bearer <token>` (bỏ qua cookie) | API cho app PySide6, Flutter | 401 JSON |
| `Depends(web_auth.cookie_user)` | chỉ cookie `access_token` (bỏ qua header) | trang web server-render | 303 về trang đăng nhập (đường dẫn ngoài `/api/`) |

Không token, sai tiền tố, token hỏng, sai chữ ký, hết hạn, sai `typ`, Hàm nạp người dùng trả `None` đều ném `NotAuthenticatedError` (lớp con `HTTPException`): 401, `{"detail": UNAUTHORIZED_MESSAGE}` (một thông báo tiếng Việt cố định), header `WWW-Authenticate: Bearer`. Lý do cụ thể chỉ ghi log mức WARNING qua logger `core_kit.web.auth`, không bao giờ kèm token. Cách gửi token khác (ví dụ WebSocket) gọi `await web_auth.authenticate(token)` để dùng chung đường kiểm và nhớ tạm.

`install_auth_handlers(app, *, login_path="/login", render_forbidden=None)` gắn handler cho lỗi xác thực và mã 403, gọi một lần sau khi tạo `FastAPI()`. Phân biệt API với trang web theo tiền tố `/api/` (`is_api_path(path)`):

- Đường dẫn `/api` hoặc `/api/...`: lỗi xác thực trả 401 JSON như trên; 403 (`HTTPException(status_code=403, detail=...)` do dependency kiểm quyền của app ném) trả `{"detail": ...}`.
- Đường dẫn khác: lỗi xác thực trả 303 tới `login_path`; 403 gọi `render_forbidden(request, exc)` (đồng bộ hoặc `async`, trả `Response`, thường là template 403 của app), không có thì trả trang chữ thuần mã 403.
- Các lỗi HTTP khác giữ cách xử lý mặc định của FastAPI. Mô hình quyền do app tự viết.

Cookie cho trang web: sau khi `POST /login` kiểm đúng, `web_auth.set_login_cookie(response, issued)` đặt cookie `access_token` (`HttpOnly`, `SameSite=Lax`, `Path=/`, `Max-Age` = số giây còn lại tới `issued.expires_at`, `Secure` theo `cookie_secure`); `POST /logout` gọi `web_auth.clear_login_cookie(response)`. Không đặt token trên URL. Ví dụ đầy đủ ở mục 2.7.4.

#### 2.7.3. Đăng nhập API chuẩn (`core_kit.web.login`)

Cần extra `web` và `auth`. `make_auth_router(web_auth, check_credentials, user_to_dict, *, throttle=None)` trả `APIRouter` để app gắn bằng `app.include_router(...)`:

- `POST /api/v1/auth/login`, body JSON `{"username": ..., "password": ...}`:
  - đúng: 200 với response đăng nhập chuẩn (bên dưới), xóa bộ đếm lần sai;
  - sai username hay sai mật khẩu: 401 `{"detail": LOGIN_FAILED_MESSAGE}` (một thông báo cho cả hai);
  - đang bị Khóa đăng nhập tạm: 429 kèm header `Retry-After` (giây), không gọi `check_credentials`.
- `GET /api/v1/auth/me` (dependency Bearer): object `user` của người dùng hiện tại.
- Không có route logout phía API: client tự bỏ token.

Hai hàm của app, đồng bộ (chạy trong threadpool) hoặc `async`:

- `check_credentials(username, password)`: Hàm kiểm thông tin đăng nhập, trả người dùng hoặc `None` (mẫu ở mục 2.6.1, gọi `dummy_verify` khi username không tồn tại).
- `user_to_dict(user)`: dựng object `user`, là `dict` có ít nhất `id`, `username`, `full_name`; field app thêm (quyền, phòng ban, menu) giữ nguyên. `id` là khóa chính mà Hàm nạp người dùng nhận lại dưới dạng `sub`.

`throttle` là `LoginThrottle` dùng chung với form đăng nhập web của app; bỏ trống thì router tự tạo một `LoginThrottle()` riêng.

Response đăng nhập chuẩn (snake_case, đúng bốn khóa):

```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer",
  "expires_at": "2026-12-03T20:30:00Z",
  "user": {"id": 1, "username": "admin", "full_name": "Quản trị viên"}
}
```

Endpoint đăng nhập không mật khẩu do app viết (QR, khuôn mặt) kiểm danh tính phía server rồi gọi `build_login_response(auth, user)` để trả đúng hình dạng trên: `auth` là `AuthManager` hoặc `WebAuth`, `user` là `dict` như `user_to_dict` trả; thiếu khóa bắt buộc hoặc `id` rỗng thì ném `UserPayloadError`.

#### 2.7.4. Ví dụ lắp ráp tối thiểu

Một app FastAPI có đăng nhập API (Bearer), một route API cần đăng nhập, và trang web dùng cookie với form `POST /login` / `POST /logout`. Kho người dùng là list trong bộ nhớ cho gọn; app thật đọc DB. Form cần `python-multipart` (mục 1).

```python
from html import escape
from typing import Annotated

from fastapi import Depends, FastAPI, Form
from fastapi.responses import HTMLResponse, RedirectResponse

from core_kit.auth import AuthManager, LoginThrottle, dummy_verify, hash_password, verify_password
from core_kit.config import BaseAppSettings
from core_kit.web.auth import WebAuth, install_auth_handlers
from core_kit.web.login import make_auth_router

settings = BaseAppSettings()  # SECRET_KEY, ACCESS_TOKEN_EXPIRE_MINUTES, COOKIE_SECURE từ .env

USERS = [
    {"id": 1, "username": "admin", "full_name": "Quản trị viên",
     "password_hash": hash_password("matkhau-123"), "is_active": True},
]


def load_user(sub: str) -> dict | None:
    """Hàm nạp người dùng: None khi không tồn tại hoặc bị khóa."""
    user = next((u for u in USERS if str(u["id"]) == sub), None)
    return user if user is not None and user["is_active"] else None


def check_credentials(username: str, password: str) -> dict | None:
    user = next((u for u in USERS if u["username"] == username), None)
    if user is None:
        dummy_verify(password)
        return None
    if not user["is_active"] or not verify_password(password, user["password_hash"]):
        return None
    return user


def user_to_dict(user: dict) -> dict:
    return {"id": user["id"], "username": user["username"], "full_name": user["full_name"]}


auth = WebAuth(AuthManager.from_settings(settings), load_user, cookie_secure=settings.cookie_secure)
throttle = LoginThrottle()  # dùng chung cho API và form web

app = FastAPI()
install_auth_handlers(app, login_path="/login")
app.include_router(make_auth_router(auth, check_credentials, user_to_dict, throttle=throttle))


@app.get("/api/v1/orders")
def list_orders(user: Annotated[dict, Depends(auth.bearer_user)]):
    return {"owner": user["username"], "items": []}


@app.get("/")
def home(user: Annotated[dict, Depends(auth.cookie_user)]):
    return HTMLResponse(f"<h1>Xin chào {escape(user['full_name'])}</h1>"
                        '<form method="post" action="/logout"><button>Đăng xuất</button></form>')


LOGIN_FORM = ('<form method="post" action="/login">{error}'
              '<input name="username"><input name="password" type="password">'
              "<button>Đăng nhập</button></form>")


@app.get("/login")
def login_page():
    return HTMLResponse(LOGIN_FORM.format(error=""))


@app.post("/login")
def login_submit(username: Annotated[str, Form()], password: Annotated[str, Form()]):
    with throttle.attempt(username) as attempt:
        if not attempt.admitted:
            error = f"<p>Đăng nhập sai quá nhiều lần. Thử lại sau {attempt.retry_after} giây.</p>"
            return HTMLResponse(LOGIN_FORM.format(error=error), status_code=429,
                                headers={"Retry-After": str(attempt.retry_after)})
        user = check_credentials(username, password)
        if user is None:
            attempt.record_failure()
            error = "<p>Tên đăng nhập hoặc mật khẩu không đúng.</p>"
            return HTMLResponse(LOGIN_FORM.format(error=error), status_code=401)
        attempt.record_success()

    response = RedirectResponse("/", status_code=303)
    auth.set_login_cookie(response, auth.manager.issue_token(user["id"]))
    return response


@app.post("/logout")
def logout():
    response = RedirectResponse("/login", status_code=303)
    auth.clear_login_cookie(response)
    return response
```

- App PySide6 / Flutter gọi `POST /api/v1/auth/login`, giữ `access_token` và gửi `Authorization: Bearer` tới `/api/v1/orders`; thiếu hay sai token nhận 401 JSON.
- Trình duyệt vào `/` khi chưa đăng nhập bị chuyển 303 tới `/login`; đăng nhập đúng nhận cookie `access_token` và 303 về `/`; `POST /logout` xóa cookie. Cookie không thay được header cho route dùng `bearer_user` như `/api/v1/orders`.
- Route sync (`def`) chạy trong threadpool, nên bcrypt trong `check_credentials` không chặn event loop.

### 2.8. Công cụ mã hóa cấu hình .env (`core_kit.tools.encrypt_env`)

#### Cách 1: Sử dụng qua dòng lệnh (CLI)
Sau khi cài đặt `core_kit`, lệnh `encrypt-env` (hoặc `core-kit-encrypt-env`) có sẵn trong terminal:
```bash
# 1. Nhập trực tiếp qua tham số:
encrypt-env "MatKhauCanMaHoa"

# 2. Hoặc chạy không có tham số để nhập ẩn từ bàn phím (tránh lộ trên màn hình):
encrypt-env

# 3. Chạy qua module python (nếu không cài CLI vào PATH):
py -m core_kit.tools.encrypt_env "MatKhauCanMaHoa"

# 4. Tùy biến khóa mã hóa (nếu dự án cần dùng khóa riêng):
encrypt-env "MatKhauCanMaHoa" --key "32_URLSAFE_BASE64_KEY="
```

#### Cách 2: Gọi trực tiếp từ code Python
```python
from core_kit.utils.crypto import encrypt_val, decrypt_val

# Mã hóa chuỗi với tiền tố enc:
ciphertext = encrypt_val("MySecretDbPassword")
# -> enc:gAAAAAB...

# Giải mã chuỗi
plaintext = decrypt_val(ciphertext)
# -> MySecretDbPassword
```

### 2.9. Đóng gói exe và phát hành bản giao khách (`corekit build` / `corekit release`)

Cài `core-kit[build]` vào dependency group `dev` của app (xem mục 1), rồi chạy trong thư mục app (`apps/<tên>/`). Lệnh chỉ đọc `pyproject.toml` ở thư mục hiện tại. Backend đóng gói duy nhất là **Nuitka**; mặc định Nuitka tự tải công cụ còn thiếu (trình biên dịch C MinGW64, Dependency Walker), tắt được bằng `downloads = false` (xem dưới).

```toml
[tool.corekit.build]
company = "Công ty ABC"              # tùy chọn, ghi vào thông tin file exe
report = "build/reports/{target}-{mode}.xml"  # tùy chọn: báo cáo build Nuitka (--report) cho mọi target

[[tool.corekit.build.targets]]      # lặp khối này cho mỗi exe (ví dụ UI + tool CLI)
name = "MyApp"                       # tên exe và tên sản phẩm
entry = "main.py"                    # mặc định main.py (chuẩn v1.2.0)
icon = "assets/icon.ico"
windowed = true                      # app giao diện, không hiện cửa sổ cmd
onefile = false                      # true: một file exe duy nhất
datas = [                            # dữ liệu chỉ đọc gom vào bản build (thư mục hoặc file)
    "assets/",                       #   chuỗi: giữ đúng đường dẫn nguồn trong bản build
    { src = "src/my_app/ui", dest = "ui" },   # bảng: đổi đích (tương đối trong bản build)
]
plugins = ["pyside6"]                # plugin Nuitka, khai tường minh
copy = [                             # chép nguyên vẹn ra cạnh exe, khách sửa/thay được
    "models/",
    { src = "deploy/special_price.txt", dest = "special_price.txt" },
]
extra_args = []                      # truyền thẳng cho Nuitka khi schema không đủ
# report = "build/probe-report.xml"  # tùy chọn: thay report chung cho riêng target này

[tool.corekit.build.nuitka]          # tùy chọn: môi trường của máy build cho Nuitka (v0.9.0)
cache_dir = "D:/nuitka/cache"        # NUITKA_CACHE_DIR; thiếu thì corekit tạo
downloads_dir = "D:/nuitka/downloads"  # NUITKA_CACHE_DIR_DOWNLOADS (công cụ tải sẵn); thiếu thì dừng
temp_dir = "D:/nuitka/tmp"           # TMP và TEMP; thiếu thì corekit tạo
update_check = false                 # false: NUITKA_UPDATE_CHECK=never
downloads = false                    # false: không truyền --assume-yes-for-downloads, Nuitka không tự tải
python_path = ["src"]                # PYTHONPATH (thay hẳn giá trị của shell); thiếu thư mục thì dừng
required_paths = ["{downloads_dir}/depends/x86_64/depends.exe"]  # phải có trước khi build; thiếu thì dừng
env = { YOLO_AUTOINSTALL = "False" } # biến khác cho tiến trình Nuitka

[tool.corekit.release]
include = ["docs/HUONG_DAN.pdf"]     # tài liệu đi kèm bản giao khách
health_path = "/health"             # đường dẫn health ghi vào release.json (mặc định /health, phải bắt đầu bằng /)
```

**`uv run corekit build`** hỏi chế độ (Enter = giao khách) và, khi có nhiều target, target cần build (Enter = tất cả). Kết quả ở `build/<fast|release>/<name>/` kèm các mục `copy` — bấm exe là chạy:

- chế độ Nhanh chép `.env` của app (hoặc `.env.example` nếu chưa có `.env`);
- chế độ Giao khách **không bao giờ chép `.env`** (cấu hình thật của máy build), chỉ chép `.env.example`: tạo `.env` cạnh exe trước khi chạy (từ v0.9.0).

`datas` và `copy` nhận chuỗi (đích = đường dẫn nguồn, như trước) hoặc bảng `{ src = "...", dest = "..." }`; `dest` là đường dẫn tương đối nằm trong thư mục kết quả (không tuyệt đối, không `..`). Không khai `.env` hay thư mục runtime (`data`, `logs`, `secrets`) ở nguồn lẫn đích.

**Môi trường cho Nuitka** (`[tool.corekit.build.nuitka]`, mọi khóa tùy chọn): app khai một lần trong `pyproject.toml`, không phải đặt biến trong shell. Đường dẫn tương đối tính từ thư mục app.

- Trước khi gọi Nuitka (cho bất kỳ target nào, và ở `corekit release` trước khi đổi version), lệnh kiểm: `downloads_dir`, mỗi thư mục `python_path`, mỗi mục `required_paths` phải tồn tại; `cache_dir`/`temp_dir` không được là file. Thiếu thì lệnh dừng, mã 1, thông báo nêu tên khóa và đường dẫn thiếu.
- `required_paths` dùng được `{cache_dir}`, `{downloads_dir}`, `{temp_dir}` (phải được khai). Ví dụ trên: Dependency Walker phải có sẵn khi `downloads = false`, vì Nuitka cần nó ở cuối build.
- `downloads = false`: không truyền `--assume-yes-for-downloads` và chạy Nuitka với stdin rỗng, nên câu hỏi tải của Nuitka nhận câu trả lời "no": Nuitka không tải, dừng với lỗi khi công cụ đó là bắt buộc. Bỏ trống: như trước (`true`).
- `env` không nhận các biến đã có khóa riêng (`PYTHONPATH`, `TMP`, `TEMP`, `NUITKA_CACHE_DIR`, `NUITKA_CACHE_DIR_DOWNLOADS`, `NUITKA_UPDATE_CHECK`). Biến không khai giữ giá trị của shell. Lệnh in tên các biến đặt cho Nuitka, không in giá trị.

**Báo cáo build** (`report`, ở `[tool.corekit.build]` cho mọi target hoặc ở từng target): đường dẫn file XML Nuitka ghi (`--report`), dùng được `{target}` và `{mode}` (`fast`/`release`). Báo cáo cũ bị xóa trước khi build; không được đặt trong thư mục kết quả hay `.staging` (báo cáo chứa đường dẫn của máy build). Bỏ trống: không có báo cáo, như trước.

| | Nhanh (`--fast`) | Giao khách (`--release`, mặc định) |
|---|---|---|
| LTO | tắt | bật |
| `--deployment` | tắt (giữ kiểm tra tương thích để dò lỗi thiếu module) | bật |
| Console | `attach` (chạy từ cmd thấy traceback) | theo `windowed` |

Chạy không tương tác (CI): `corekit build --release --target MyApp` (`--target` lặp được; thiếu thì build tất cả, thiếu chế độ thì báo lỗi).

**`uv run corekit release`** lần lượt:
1. kiểm git sạch;
2. chọn version (patch/minor/major/giữ nguyên; CI: `--bump patch`), từ chối nếu tag đã tồn tại;
3. kiểm `.env.example`, các mục `include`, mục CHANGELOG của version mới (thiếu thì cảnh báo, hỏi tiếp tục);
4. ghi version vào `pyproject.toml` (và `uv lock`), build giao khách mọi target — lỗi thì trả lại như cũ;
5. đóng `dist/<name>-<version>-win-x64.zip` cho mỗi target: một thư mục gốc `<name>-<version>/`, **không có `.env`**, luôn có `.env.example`, kèm `include` và Manifest phát hành `release.json`;
6. commit `chore(release): <app> vX.Y.Z` + tag `<app>-vX.Y.Z`;
7. hỏi (mặc định Không; CI: `--publish`/`--no-publish`) rồi mới push và tạo GitHub Release kèm các zip (cần GitHub CLI `gh`), notes lấy từ CHANGELOG hoặc tự sinh.

**Manifest phát hành `release.json`** nằm ở gốc mỗi zip (ngang `.env.example`), để công cụ cài (ví dụ `nssm_manager`) biết đang cài repo nào, app nào, version nào và gọi health ở đâu mà không đoán từ tên file. Mỗi zip một manifest đúng target của nó:

```json
{
  "repo": "kho",
  "app": "server",
  "target": "KhoServer",
  "version": "1.2.0",
  "built_at": "2026-11-11T09:30:00+07:00",
  "health_path": "/health",
  "core_kit": "0.4.0"
}
```

- `repo`: tên thư mục gốc repo git chứa app (không có `.git` thì tên thư mục app);
- `app`: `[project].name`;
- `target`: tên Build Target;
- `built_at`: ISO 8601, giờ địa phương kèm offset;
- `health_path`: `[tool.corekit.release].health_path`, mặc định `/health`; công cụ cài ghép với port thành Health URL. Phải là chuỗi bắt đầu bằng `/`, sai kiểu thì lệnh dừng với lỗi cấu hình như các khóa khác;
- `core_kit`: version `core_kit` chạy lệnh release.

Code app nên dùng `core_kit.utils.app_dir()` (thư mục chứa exe: `.env`, `models/`), `data_dir()` (dữ liệu sinh lúc chạy: `logs/`, SQLite...; theo biến môi trường `DATA_DIR` nếu có) và `bundle_dir()` (dữ liệu gom kèm `datas`) thay cho `__file__`, vì bản onefile chạy từ thư mục giải nén tạm (xem mục 2.6.2).
