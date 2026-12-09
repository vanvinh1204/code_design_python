# Changelog

Tất cả các thay đổi đáng chú ý của thư viện `core_kit` sẽ được ghi chép tại tệp này.

Định dạng tuân theo [Keep a Changelog](https://keepachangelog.com/vi/1.1.0/)
và quy chuẩn [Semantic Versioning](https://semver.org/lang/vi/).

---

## [Unreleased]

---

## [0.9.0] - 2026-12-09

Sửa các thiếu sót của `corekit build` mà app bãi xe và app hóa đơn của `alpr_project` vấp phải khi thử Nuitka. App khai toàn bộ điều kiện build trong `pyproject.toml`, không phải đặt biến môi trường trong shell. README mục 2.9 có ví dụ đầy đủ.

### Đã thêm (Added)
- **`[tool.corekit.build.nuitka]`**: môi trường của máy build cho tiến trình Nuitka, mọi khóa tùy chọn; đường dẫn tương đối tính từ thư mục app.
  - `cache_dir` → `NUITKA_CACHE_DIR`, `temp_dir` → `TMP` và `TEMP` (corekit tạo thư mục khi thiếu); `downloads_dir` → `NUITKA_CACHE_DIR_DOWNLOADS` (thư mục công cụ tải sẵn, phải tồn tại); `update_check = false` → `NUITKA_UPDATE_CHECK=never`; `python_path` → `PYTHONPATH` (thay hẳn giá trị của shell, mỗi thư mục phải tồn tại); `env` cho các biến khác (không nhận biến đã có khóa riêng).
  - `required_paths`: các file/thư mục phải có trước khi build, dùng được `{cache_dir}`, `{downloads_dir}`, `{temp_dir}` (ví dụ `"{downloads_dir}/depends/x86_64/depends.exe"`).
  - Kiểm trước khi gọi Nuitka cho bất kỳ target nào (và ở `corekit release` trước khi đổi version): thiếu thứ đã khai là bắt buộc thì lệnh dừng, mã 1, thông báo nêu tên khóa và đường dẫn thiếu. Khóa lạ hoặc sai kiểu cũng dừng.
  - Lệnh in tên các biến đặt cho Nuitka, không in giá trị.
- **`downloads = false`** (trong `[tool.corekit.build.nuitka]`): không truyền `--assume-yes-for-downloads` và chạy Nuitka với stdin từ thiết bị rỗng, nên Nuitka không tự tải công cụ (câu hỏi tải nhận câu trả lời "no"). Mặc định vẫn `true` như trước.
- **Đổi đích của `datas` và `copy`**: mỗi phần tử là chuỗi (như trước, đích = đường dẫn nguồn) hoặc bảng `{ src = "...", dest = "..." }`; `dest` tương đối, nằm trong thư mục kết quả (không tuyệt đối, không `..`).
- **Báo cáo build** `report`: ở `[tool.corekit.build]` (mọi target) hoặc ở từng target (thay cho cái chung); truyền `--report=<file>` cho Nuitka, dùng được `{target}` và `{mode}`. Báo cáo cũ bị xóa trước khi build; không được nằm trong thư mục kết quả hay `.staging`. Bỏ trống thì không có báo cáo như trước.
- Cổng `Ports.run` nhận thêm từ khóa `env` (biến đặt chồng lên môi trường kế thừa) và `no_input` (stdin rỗng). `corekit build` chỉ truyền hai từ khóa này khi app khai `[tool.corekit.build.nuitka]`, nên cổng giả viết cho bản cũ vẫn chạy với cấu hình cũ.

### Thay đổi (Changed) — hành vi khác bản 0.8.0
- **Chế độ Giao khách (`corekit build --release`, và bước build của `corekit release`) không còn chép `.env` của app vào `build/release/<name>/`**; luôn chép `.env.example` (thiếu thì cảnh báo). Muốn chạy thử bản Giao khách ngay trong thư mục build thì tạo `.env` ở đó bằng tay. Chế độ Nhanh giữ như cũ. Zip của `corekit release` không đổi (vốn đã không có `.env`).
- `datas`/`copy` từ chối `.env` (ở nguồn hoặc đích) và thư mục runtime ở đích (trước đây chỉ kiểm nguồn). Không app nào đã biết dùng các giá trị này.
- `BuildTarget.datas`/`BuildTarget.copy` (API nội bộ của CLI) là bộ `PathMapping(src, dest)` thay cho chuỗi.

---

## [0.8.0] - 2026-12-07

### Đã thêm (Added)
- `DatabaseManager` dùng được cho app desktop nhiều luồng chạy câu lệnh trên `Connection`, không qua ORM:
  - Tham số chỉ-từ-khóa mới `pool_size`, `max_overflow`, `pool_timeout` (số giây chờ kết nối rảnh trước khi nhận `sqlalchemy.exc.TimeoutError`), chuyển thẳng cho nhóm kết nối. Bỏ trống (mặc định `None`) thì giữ mặc định của SQLAlchemy như v0.7.0; SQLite trong bộ nhớ (nhóm không nhận các tham số này) vẫn chạy khi không truyền.
  - `db_url` nhận cả `sqlalchemy.engine.URL` ghép trong bộ nhớ, không buộc ghép thành chuỗi có mật khẩu. `migrate()` nhận cả hai dạng. Mật khẩu không vào log (kể cả `echo=True`) hay `repr` của engine/URL; lỗi lúc tạo engine có chứa mật khẩu vẫn được ném thành `RedactedDatabaseError`.
  - Thời gian chờ kết nối của driver đặt trong URL (ví dụ `query={"connect_timeout": "5"}` với `psycopg`); `pool_pre_ping` vẫn bật mặc định; `db.engine.dispose()` đóng nhóm cũ trước khi tạo manager mới khi đổi thiết lập kết nối. README mục 2.2 có ví dụ.

---

## [0.7.0] - 2026-12-06

### Đã thêm (Added)
- **`MigrationSet`** (`core_kit.database`): bộ migration Alembic của một app, chạy trên kết nối do app điều khiển. Chỉ dùng thư mục `versions/`; không nạp `env.py` hay `alembic.ini`, nên không cần model SQLAlchemy và không dính lớp `Base` của `core_kit`.
  - `MigrationSet(script_location="migrations", *, version_table="alembic_version")`: thư mục tìm như `apply_migrations` (đường dẫn tuyệt đối dùng nguyên; đường dẫn tương đối tìm trong Bundle Dir, rồi App Dir cạnh exe khi đã đóng gói, rồi thư mục hiện tại). Thiếu thư mục thì `FileNotFoundError` ngay lúc tạo; `version_table` rỗng thì `ValueError`.
  - **Bảng phiên bản** đặt riêng cho từng app (`version_table`), mặc định `alembic_version` (`DEFAULT_VERSION_TABLE`): hai app dùng chung một DB không ghi đè phiên bản của nhau.
  - `upgrade(bind, revision="head")`: chạy các revision còn thiếu. `stamp(bind, revision="head")`: **ghi nhận phiên bản** cho DB đã có bảng mà không chạy migration nào.
  - `head()`: phiên bản đích, chỉ đọc file revision, không cần DB. `current(bind)` và `status(bind)` (trả `MigrationStatus` gồm `current`, `head`, `has_version_table`, `current_is_known`, và `is_up_to_date`, `needs_upgrade`, `is_ahead`): hỏi phiên bản hiện tại so với phiên bản đích, không chạy migration, không ghi gì. `is_ahead` là DB mang phiên bản mà bộ migration không biết (app cũ mở DB đã được bản mới nâng cấp).
  - `bind` là `Connection`, `Engine`, chuỗi URL hoặc `sqlalchemy.engine.URL`. `Connection` đang trong giao dịch (`conn.begin()`, `engine.begin()` hay autobegin) thì công việc nhập vào giao dịch đó, không commit, không rollback: app gộp bước của mình, `stamp` và `upgrade` vào một giao dịch rồi tự commit hoặc rollback một lần. `Connection` chưa có giao dịch: `upgrade`/`stamp` tự mở và commit; các hàm chỉ đọc trả kết nối về trạng thái ngoài giao dịch. `Engine`/URL: mở một kết nối, `upgrade`/`stamp` chạy trong một giao dịch.
- `mask_database_url(url)`: chuỗi kết nối an toàn để ghi log (mật khẩu và giá trị tham số query kiểu `password` thành `***`; chuỗi không đọc được thì trả một nhãn cố định, không lặp lại chuỗi gốc).
- `RedactedDatabaseError`: ném thay cho một lỗi mà nội dung (hoặc lỗi gốc trong chuỗi `__cause__`/`__context__`) chứa mật khẩu DB; thông điệp giữ nguyên nội dung với mật khẩu đã che, `original_type` là tên lớp lỗi gốc, không giữ tham chiếu tới lỗi gốc. Lỗi không chứa mật khẩu giữ nguyên kiểu như trước.

### Đã sửa (Fixed)
- `apply_migrations` / `DatabaseManager.migrate` không còn ghi nguyên chuỗi kết nối (kể cả mật khẩu) vào log: dòng log dùng `mask_database_url`; dòng log lỗi che mật khẩu; lỗi có chứa mật khẩu được ném thành `RedactedDatabaseError`. Cùng cơ chế cho `create_migration` và cho lúc `DatabaseManager` tạo engine. `MigrationSet` không ghi chuỗi kết nối vào log.
- `apply_migrations`, `create_migration`, `get_alembic_config` nhận chuỗi kết nối có ký tự `%` (mật khẩu đã URL-encode): trước đây `ConfigParser` của Alembic từ chối và ném lỗi trích nguyên chuỗi kết nối. Nay `%` được nhân đôi khi ghi vào cấu hình Alembic. Lưu ý: nếu app đã tự nhân đôi `%` để lách lỗi cũ thì bỏ bước đó.

---

## [0.6.1] - 2026-12-04

### Đã sửa (Fixed)
- `setup_logger` chạy được trong exe không console (PyInstaller windowed, Nuitka `--windows-console-mode=disable`), nơi `sys.stdout` là `None`: trước đây loguru ném `TypeError: Cannot log to objects of type 'NoneType'` ngay lúc khởi tạo làm app chết khi mở. Nay không có `sys.stdout` thì bỏ đầu ghi console, log vẫn ghi vào file; có `sys.stdout` thì như cũ. Nhánh dự phòng `logging` chuẩn (khi chưa cài loguru) cũng bỏ handler console trong trường hợp này, thay vì để `StreamHandler(None)` âm thầm ghi ra `sys.stderr`.
- `setup_logger` không còn ghi giá trị biến cục bộ vào log khi ghi một exception (`logger.exception`, `logger.opt(exception=...)`, hay bản ghi `logging` chuẩn có `exc_info` được chuyển sang loguru): trước đây các đầu ghi dùng mặc định `diagnose=True` của loguru nên traceback kèm giá trị từng biến trên dòng lỗi, mật khẩu DB hay mật khẩu thiết bị nằm trong biến cục bộ lọt vào file log. Nay cả đầu ghi file lẫn console đều `diagnose=False` (console cũng bị NSSM ghi lại thành file); traceback vẫn đủ dòng code, loại và thông điệp lỗi, `backtrace` giữ nguyên. Tham số mới `diagnose: bool = False` để bật lại khi gỡ lỗi trên máy dev.

---

## [0.6.0] - 2026-12-03

### Thay đổi phá vỡ (Breaking) — Khóa ký và Access Token
- `AuthManager(secret_key, *, expire_minutes=720, clock=None)` kiểm Khóa ký ngay lúc khởi tạo: trống, ngắn hơn 32 ký tự (không tính khoảng trắng hai đầu) hoặc là giá trị mẫu (`change-me`, `changeme`, `replace-with-strong-secret`, ...; không phân biệt hoa thường) thì ném `AuthConfigError` nêu lý do và lệnh sinh khóa, không in giá trị khóa. Thời hạn ngoài khoảng 1-1440 phút cũng ném `AuthConfigError`. **Cách thay:** sinh khóa bằng `python -c "import secrets; print(secrets.token_urlsafe(48))"` rồi đặt vào `SECRET_KEY`; mọi Access Token cũ mất hiệu lực một lần.
- Bỏ tham số `algorithm` và `default_expire_minutes` của `AuthManager` cùng các thuộc tính công khai `secret_key`, `algorithm`, `default_expire_minutes`; thuật toán cố định HS256, token ký HS512 hay `none` bị từ chối. Thời hạn giờ là tham số chỉ-từ-khóa `expire_minutes` (gọi kiểu cũ `AuthManager(key, "HS256", 60)` ném `TypeError`). **Cách thay:** `AuthManager(key, expire_minutes=60)` hoặc `AuthManager.from_settings(settings)`.
- `AuthManager.issue_token(subject)` trả `IssuedToken(token, expires_at)` (`expires_at` là datetime UTC) thay vì chuỗi; payload đúng bốn claim `sub` (chuỗi), `exp`, `iat`, `typ=access`. Bỏ tham số `claims` và `expires_delta`. Token do bản cũ phát (không có `typ`) bị từ chối với lý do `missing_claim`. **Cách thay:** đọc `issued.token`; quyền và thông tin người dùng lấy từ Hàm nạp người dùng mỗi request, không nhúng vào token; thời hạn đặt một lần qua `expire_minutes` / `ACCESS_TOKEN_EXPIRE_MINUTES`.
- `AuthManager.verify_token(token)` trả giá trị `sub` (chuỗi) thay vì payload, và ném `InvalidTokenError` (thuộc tính `reason` là `TokenErrorReason`: `missing`, `invalid`, `expired`, `wrong_type`, `missing_claim`) thay vì trả `None`. Hết hạn so với đồng hồ tiêm vào (`clock`); `exp` / `iat` không phải số hữu hạn (NaN, vô cực) bị từ chối với lý do `invalid`. **Cách thay:** bắt `InvalidTokenError` thay cho kiểm `is None`; đọc người dùng bằng `sub` thay vì `payload["sub"]`.
- `AuthManager.from_settings(settings, *, clock=None)` đọc `secret_key` và `access_token_expire_minutes`, không còn giá trị dự phòng (trước đây thiếu field thì dùng một khóa mặc định viết sẵn và HS256); không đọc `jwt_algorithm` nữa. Thiếu field hay khóa `None` thì ném `AuthConfigError`. **Cách thay:** kế thừa `BaseAppSettings` (hoặc khai hai field này) và đặt `SECRET_KEY`.
- Bỏ `AuthManager.hash_password` / `AuthManager.verify_password`. **Cách thay:** gọi hàm cấp module `core_kit.auth.hash_password` / `verify_password`.
- Bỏ `core_kit.auth.create_access_token` / `decode_access_token` (xóa cả module `core_kit.auth.jwt`). **Cách thay:** `AuthManager.issue_token` / `verify_token`.
- `BaseAppSettings`: bỏ field `jwt_algorithm`; `secret_key` mặc định `None` (không còn khóa mặc định trong mã nguồn; khóa mặc định cũ giờ bị từ chối như giá trị mẫu); `access_token_expire_minutes` mặc định 720 (trước là 1440). **Cách thay:** xóa `JWT_ALGORITHM` khỏi `.env`; app `service` phải đặt `SECRET_KEY`; đặt `ACCESS_TOKEN_EXPIRE_MINUTES=1440` nếu cần giữ thời hạn 24 giờ cũ.
- `hash_password` ném `PasswordPolicyError` (lớp con `ValueError`) khi mật khẩu dài hơn 72 byte UTF-8, thay vì để bcrypt cắt bớt âm thầm (bcrypt 4.x) hoặc ném `ValueError` chung (bcrypt 5.x). Giới hạn tính theo byte: chữ có dấu tiếng Việt chiếm 2-3 byte. **Cách thay:** gọi `validate_password` ở màn hình đặt / đổi mật khẩu trước khi băm và hiển thị thông điệp của `PasswordPolicyError`.
- `BaseApiClient`: 401 cho request có kèm token giờ ném `core_kit.api_client.UnauthorizedError` thay vì `httpx.HTTPStatusError` (và xóa phiên). Các lỗi HTTP khác (403, 429, 5xx, ...) và 401 của request không kèm token giữ nguyên `httpx.HTTPStatusError`. **Cách thay:** code đang bắt `httpx.HTTPStatusError` để xử lý 401 chuyển sang bắt `UnauthorizedError`, hoặc nối `on_session_end` để quay về màn hình đăng nhập.

### Đã thêm (Added)
- `AuthManager.now()` trả giờ hiện tại theo đồng hồ của `AuthManager` (datetime UTC có múi giờ; giá trị naive của đồng hồ coi là UTC), cùng đồng hồ dùng để phát và kiểm token; ví dụ thời gian còn lại của token là `issued.expires_at - manager.now()`.
- Chính sách mật khẩu trong `core_kit.auth`: `validate_password(password)` ném `PasswordPolicyError` (lớp con của `ValueError`) khi mật khẩu ngắn hơn 8 ký tự (`MIN_PASSWORD_LENGTH`) hoặc dài hơn 72 byte UTF-8 (`MAX_PASSWORD_BYTES`); thông điệp tiếng Việt, không chứa mật khẩu, hiển thị thẳng được cho người dùng. App gọi ở màn hình đặt và đổi mật khẩu.
- `core_kit.auth.dummy_verify(password)`: chạy một phép kiểm bcrypt giả (cùng độ khó với `hash_password`), để hàm kiểm thông tin đăng nhập của app gọi khi username không tồn tại, cho thời gian phản hồi gần bằng trường hợp sai mật khẩu.
- `core_kit.auth.LoginThrottle(max_failures=5, lockout_seconds=300, clock=time.monotonic)`: **Khóa đăng nhập tạm** trong bộ nhớ, an toàn với nhiều luồng, không import FastAPI. Ba thao tác: `retry_after(username)` trả số giây còn bị khóa (làm tròn lên, 0 khi không khóa, dùng thẳng cho header `Retry-After`), `record_failure(username)`, `record_success(username)` (xóa bộ đếm). Lần sai thứ 5 liên tiếp khóa 300 giây; hai lần sai cách nhau quá 300 giây thì chuỗi tính lại từ đầu; lần sai trong lúc khóa không kéo dài khóa; lần đúng trong lúc khóa không mở khóa.
  - **Nhận lượt nguyên tử** `with throttle.attempt(username) as attempt:` (trả `LoginAttempt`, xuất ở `core_kit.auth`): dưới khóa của đối tượng, hoặc từ chối lượt (`attempt.admitted` là `False`, `attempt.retry_after` là số giây còn khóa, hoặc `BUSY_RETRY_AFTER` = 1 khi mọi chỗ còn lại đang bị lượt dở dang giữ), hoặc nhận lượt và giữ một chỗ. Lượt được nhận kết thúc bằng `attempt.record_failure()` hoặc `attempt.record_success()` đúng một lần; ra khỏi khối `with` mà chưa kết thúc (ví dụ hàm kiểm của app ném lỗi) thì chỗ được trả lại, không tính là lần sai. Nhờ vậy với một username, số lần gọi hàm kiểm thông tin đăng nhập (đang chạy cộng đã sai) không vượt `max_failures` trước khi khóa, dù bao nhiêu request song song. Router `make_auth_router` dùng cách này; form đăng nhập web do app viết cũng phải dùng `attempt` thay vì ghép `retry_after` với `record_failure`. Username chuẩn hóa (bỏ khoảng trắng hai đầu, không phân biệt hoa thường); username không tồn tại cũng được đếm. Mục hết hạn tự dọn, `len(throttle)` là số username đang theo dõi. Đồng hồ tiêm được là hàm trả về số giây dạng `float` (kiểu `SecondsClock`, dùng chung với `WebAuth`). `max_failures` nhỏ hơn 1 hoặc `lockout_seconds` không dương thì ném `AuthConfigError`. Trạng thái nằm trong một tiến trình: chạy nhiều worker thì mỗi worker đếm riêng.
- `core_kit.api_client`: `BaseApiClient` giữ **Phiên đăng nhập** (Access Token và `expires_at`) và tự kết thúc phiên ở một chỗ:
  - `set_session(token, expires_at)` nhận datetime có múi giờ hoặc chuỗi ISO 8601 (nhận hậu tố `Z`, đúng field `expires_at` của response đăng nhập chuẩn); datetime naive ném `ValueError`. `clear_session()` xóa phiên khi đăng xuất; thuộc tính `expires_at` đọc được.
  - Tham số chỉ-từ-khóa mới của constructor: `on_session_end` (callback nhận `SessionEndReason`), `clock` (đồng hồ tiêm được, mặc định giờ UTC hệ thống), `transport` (transport `httpx` thay thế, dùng cho test).
  - Tới `expires_at` theo đồng hồ: không gửi request, xóa phiên, gọi callback với `SessionEndReason.EXPIRED`, ném `UnauthorizedError`.
  - 401 từ request đã gửi kèm token: xóa phiên, gọi callback với `SessionEndReason.REJECTED`, ném `UnauthorizedError` (có `reason` và `response`). Callback chỉ gọi một lần mỗi phiên; 401 của token cũ về muộn không xóa phiên mới.
  - 401 từ request không kèm token (lời gọi đăng nhập): vẫn ném `httpx.HTTPStatusError`, không gọi callback.
  - Không tự gửi lại request, không giữ mật khẩu, không phụ thuộc Qt hay `core_kit.auth`.
- `BaseAppSettings.cookie_secure` (biến `.env` `COOKIE_SECURE`, mặc định `False`): bật cờ `Secure` cho cookie `access_token` khi app chạy sau HTTPS.
- **Module `core_kit.web.auth`** (cần extra `web` và `auth`; thiếu extra nào thì `ImportError` nêu `core_kit[web]` hoặc `core_kit[auth]`; `import core_kit.web` cho router `/health` vẫn chạy khi không có extra `auth`): phần nối FastAPI lấy người dùng hiện tại từ Access Token.
  - `WebAuth(manager, load_user, *, cookie_secure=False, cache_seconds=0, clock=time.monotonic)`: đối tượng xác thực. `load_user` là **Hàm nạp người dùng** (đồng bộ, chạy trong threadpool, hoặc `async`) nhận `sub` dạng chuỗi, trả người dùng hoặc `None`; route nhận nguyên đối tượng nó trả ra. `cache_seconds` nhớ tạm kết quả khác `None` theo `sub`, tính từ lúc bắt đầu gọi Hàm nạp (Hàm nạp chậm không kéo dài thời gian thu hồi) (0 tới 60; ngoài khoảng ném `AuthConfigError`), đồng hồ tiêm được. Mặc định 0: Người dùng bị khóa bị từ chối ngay ở request kế tiếp.
  - `Depends(web_auth.bearer_user)`: dependency chỉ đọc header `Authorization: Bearer <token>` (bỏ qua cookie). Không header, sai tiền tố, token hỏng, sai chữ ký, hết hạn, sai `typ`, Hàm nạp người dùng trả `None` đều ném `NotAuthenticatedError` (lớp con `HTTPException`): 401, `{"detail": UNAUTHORIZED_MESSAGE}` (một thông báo tiếng Việt cố định), header `WWW-Authenticate: Bearer`. Lý do cụ thể (`missing`, `malformed_header`, `invalid`, `expired`, `wrong_type`, `missing_claim`, `user_not_found`) ghi log mức WARNING qua logger chuẩn `core_kit.web.auth`, không bao giờ kèm token.
  - `await web_auth.authenticate(token)`: đường kiểm dùng chung (kiểm token, nạp người dùng qua nhớ tạm) cho các cách gửi token khác.
  - `install_auth_handlers(app)`: gắn handler cho `NotAuthenticatedError` và mã 403; 403 do dependency kiểm quyền của app ném (`HTTPException(status_code=403, detail=...)`) trên `/api/` trả `{"detail": ...}`. Các lỗi HTTP khác giữ cách xử lý mặc định. `is_api_path(path)` phân biệt API (`/api`, `/api/...`) với trang web.
  - Cookie cho trang web server-render: `Depends(web_auth.cookie_user)` chỉ đọc cookie `access_token` (`ACCESS_TOKEN_COOKIE`), bỏ qua header `Authorization`, dùng chung đường kiểm và nhớ tạm với `bearer_user`. `web_auth.set_login_cookie(response, issued)` đặt cookie `HttpOnly`, `SameSite=Lax`, `Path=/`, `Max-Age` = số giây còn lại tới `issued.expires_at` (theo đồng hồ của `AuthManager`), `Secure` khi `cookie_secure=True`; `web_auth.clear_login_cookie(response)` xóa cookie (`Max-Age=0`).
  - `install_auth_handlers(app, *, login_path="/login", render_forbidden=None)`: trên đường dẫn ngoài `/api/`, lỗi xác thực trả 303 tới `login_path`; 403 gọi `render_forbidden(request, exc)` (đồng bộ hoặc `async`, trả `Response`) của app, không có thì trả trang chữ thuần mã 403. Cách trả trên `/api/` không đổi.
- **Module `core_kit.web.login`** (extra `web` và `auth`): đăng nhập API chuẩn.
  - `make_auth_router(web_auth, check_credentials, user_to_dict, *, throttle=None)` trả `APIRouter` gồm `POST /api/v1/auth/login` (body JSON `username`, `password`) và `GET /api/v1/auth/me` (dependency Bearer, trả object `user`); không có route logout. `check_credentials(username, password)` là hàm kiểm thông tin đăng nhập của app, trả người dùng hoặc `None`; `user_to_dict(user)` dựng object `user`; cả hai đồng bộ (chạy trong threadpool) hoặc `async`. Sai username hay sai mật khẩu đều trả 401 `{"detail": LOGIN_FAILED_MESSAGE}`. Đang bị Khóa đăng nhập tạm: 429 kèm header `Retry-After`, không gọi `check_credentials`; đăng nhập đúng xóa bộ đếm. `throttle` là `LoginThrottle` dùng chung với form đăng nhập web của app; bỏ trống thì router tự tạo một `LoginThrottle()` mặc định.
  - `build_login_response(auth, user)`: dựng response đăng nhập chuẩn cho người dùng đã xác minh (dùng cho endpoint QR / khuôn mặt do app viết). `auth` là `AuthManager` hoặc `WebAuth`; `user` là `dict` có `id`, `username`, `full_name` (field app thêm giữ nguyên). Phát Access Token với `sub = str(user["id"])` và trả đúng bốn khóa `access_token`, `token_type` (`bearer`), `expires_at` (ISO 8601 UTC, hậu tố `Z`), `user`. `user` không phải `dict`, thiếu khóa bắt buộc hoặc `id` rỗng thì ném `UserPayloadError` (lớp con `ValueError`) nêu khóa thiếu, ngay lần gọi đầu.

### Đã thay đổi (Changed)
- `hash_password` từ chối mật khẩu dài hơn 72 byte (xem mục Thay đổi phá vỡ).
- `verify_password` trả `False` với mật khẩu dài hơn 72 byte (không khớp với chuỗi băm của 72 byte đầu) và với chuỗi băm hỏng; không ném lỗi.
- `BaseApiClient`: 401 cho request có token ném `UnauthorizedError` (xem mục Thay đổi phá vỡ).
- `BaseApiClient.token` thành property; gán `client.token = ...` vẫn chạy (tương đương `set_token`, gán `None` tương đương `clear_session`). `set_token` / `clear_token` vẫn chạy; phiên đặt bằng `set_token` không có `expires_at` nên chỉ kết thúc khi nhận 401 (xem mục Ngừng khuyến nghị).

### Ngừng khuyến nghị (Deprecated)
- `BaseApiClient.set_token(token)` và gán `client.token = <chuỗi>` ném `DeprecationWarning` (chỉ vào dòng code của app): phiên đặt kiểu này không có `expires_at`, nên bỏ qua hết hạn phía client. **Cách thay:** `client.set_session(token, expires_at)` với `expires_at` của response đăng nhập chuẩn. `clear_token()` và gán `client.token = None` vẫn là bí danh im lặng của `clear_session()`.

### Đã sửa (Fixed)
- `env.py` do `init_migration_scaffold` sinh ra gọi `fileConfig(..., disable_existing_loggers=False)`: trước đây app chạy migration ngay trong tiến trình (`apply_migrations`, `DatabaseManager.migrate`) bị tắt âm thầm mọi logger đã tạo trước đó (như `core_kit.web.auth`). **Dự án đã sinh `migrations/env.py`** cần tự sửa dòng `fileConfig(config.config_file_name)` tương tự, hoặc sinh lại bằng `init_migration_scaffold(overwrite=True)` (ghi đè cả `alembic.ini` và `script.py.mako`).

---

## [0.5.0] - 2026-11-30

### Đã thêm (Added)
- `core_kit.utils.dpapi_encrypt(text)` / `dpapi_decrypt(value)` / `is_dpapi(value)`, hằng `DPAPI_PREFIX = "dpapi:"` và lỗi `DpapiError`: mã hóa bí mật người dùng nhập bằng Windows DPAPI phạm vi CurrentUser (cờ `CRYPTPROTECT_UI_FORBIDDEN`), lưu dạng `dpapi:<base64>`, chỉ đúng user Windows đó trên đúng máy đó giải được. Gọi `crypt32.dll` qua `ctypes`, không thêm phụ thuộc. Tiền tố sai, base64 hỏng hay DPAPI từ chối đều ném `DpapiError`, thông điệp không chứa giá trị; import được trên mọi nền, gọi ngoài Windows thì báo lỗi lúc gọi.
- `core_kit.config.resolve_overrides(settings_cls, raw)` / `encode_override(settings_cls, key, value)`, hằng `USER_EDITABLE` (đánh dấu field qua `json_schema_extra`), `is_user_editable(info)` (cho cửa sổ Cài đặt biết field nào hiển thị), `OverrideResult`, `OverrideError`: gộp **Giá trị ghi đè** (nhóm `config/` của `QSettings`, khóa = tên biến `.env`) vào `Settings(**result.values)` theo thứ tự Giá trị ghi đè > `.env` / biến môi trường > mặc định. Chỉ field `user_editable` được nhận; field `SecretStr` chỉ nhận Giá trị `dpapi:` (chuỗi không có tiền tố `dpapi:` hay giải mã hỏng thì bỏ, cảnh báo; giải mã hỏng còn báo trong `unreadable_secrets`); cảnh báo không chứa giá trị. Từ chối lớp có field `user_editable` không có mặc định hoặc tên giống bí mật mà không phải `SecretStr` (chỉ xét tên field tách theo `_`: có đoạn đúng bằng `secret` / `password` / `token` / `key`, như `api_key`; `keyboard_layout`, `hotkey` không tính; lớp con của `SecretStr` cũng là bí mật). Hàm thuần, không tự log, không phụ thuộc PySide6.

---

## [0.4.0] - 2026-11-12

### Đã thêm (Added)
- **Package `core_kit.web`** (extra `web`, cần `fastapi`): `make_health_router(version)` trả về `APIRouter` có `GET /health` → `200 {"status": "ok", "version": "<version>"}`. Không tự gắn vào app, không kiểm tra DB hay dịch vụ phụ thuộc, không cần xác thực; app gắn trong `entrypoints/api/` để công cụ vận hành (`nssm_manager`) biết web còn trả lời và đang chạy bản nào.
- `core_kit.utils.data_dir()` (export cạnh `app_dir()` / `bundle_dir()`): thư mục dữ liệu sinh lúc chạy (Data Dir) — là biến môi trường `DATA_DIR` nếu được đặt (tự tạo thư mục nếu chưa có), không thì bằng `app_dir()`. Chạy dev, chạy exe tay, chạy dưới Windows service đều một đường code. Glossary thêm **Data Dir**.
- `corekit release` ghi **Manifest phát hành `release.json`** vào gốc mỗi Bản giao khách (ngang `.env.example`), một manifest cho mỗi Build Target: `repo`, `app`, `target`, `version`, `built_at` (ISO 8601 kèm offset), `health_path` (mặc định `/health`, đổi qua `[tool.corekit.release].health_path`, phải bắt đầu bằng `/`), `core_kit`.

### Đã thay đổi (Changed)
- `setup_logger` neo thư mục log tương đối (mặc định `logs`) vào `data_dir()` thay vì chỉ neo vào `app_dir()` khi chạy bản đóng gói: đặt `DATA_DIR` thì log ghi vào `<DATA_DIR>/logs/` kể cả khi chạy dev; không đặt thì như trước (cạnh exe, hoặc thư mục hiện tại khi chạy dev). Đường dẫn tuyệt đối truyền vào vẫn được tôn trọng.
- Docstring module `core_kit.utils.paths` đổi ví dụ chạy dev `py main.py` thành `uv run main.py` và nêu rõ Data Dir khác App Dir ở đâu.

---

## [0.3.0] - 2026-11-07

### Đã thêm (Added)
- **CLI `corekit`** (extra `build`, cài vào dependency group `dev` của app), backend đóng gói duy nhất là Nuitka:
  - `corekit build`: đọc `[[tool.corekit.build.targets]]` (`name`, `entry`, `icon`, `windowed`, `onefile`, `datas`, `plugins`, `copy`, `extra_args`, cùng `[tool.corekit.build].company`), build từng target ra `build/<fast|release>/<name>/` kèm `.env` và các mục `copy`, bấm exe là chạy. Chọn chế độ Nhanh / Giao khách và target qua menu; cờ `--fast`, `--release`, `--target` cho CI.
  - `corekit release`: kiểm git sạch, chọn version (`--bump`), build giao khách mọi target, đóng `dist/<name>-<version>-win-x64.zip` (không `.env`, luôn có `.env.example`, kèm `[tool.corekit.release].include`), commit + tag `<app>-vX.Y.Z`, hỏi rồi mới push và tạo GitHub Release. Lỗi trước khi commit thì trả `pyproject.toml`/`uv.lock` về như cũ.
- `core_kit.utils.app_dir()` / `bundle_dir()` / `is_packaged()`: nhận diện dev, Nuitka standalone/onefile và PyInstaller.
- **Script phát hành thư viện `tools/release.py`** (hỏi trong CLI, không cờ): kiểm git sạch/nhánh `main`/tag chưa có, chọn patch/minor/major, ghi version, chốt mục `[Unreleased]` của CHANGELOG thành `[X.Y.Z] - <ngày>`, chạy pytest (lỗi thì hoàn tác), commit + tag `core_kit-vX.Y.Z`, hỏi rồi mới push và tạo GitHub Release. `tools/bump_version.py` nhận thêm tham số đường dẫn file.
- **Bộ dựng lệnh in PCL XL raster (`PCLXLRasterBuilder`)** trong `core_kit.devices`:
  - Đóng gói ảnh raster 1-bit thành job PCL XL bọc PJL, khai báo khổ giấy luôn qua `CustomMediaSize` (mm), kể cả khổ chuẩn (A4, A5, A6, Letter, ...).
  - In đúng khổ tem 102 x 148 mm trên cả ApeosPort Print 4020SD và ApeosPrint 4620 SDW mà không cần đổi cấu hình khay hay bù co giãn/dịch lề (xem ADR-0003).
  - Khay chọn qua PJL `MEDIASOURCE` truyền nguyên văn (`tray=None` mặc định: không chọn khay); không phát biến PJL khổ giấy/hướng nạp.

### Đã thay đổi (Changed)
- Tìm thư mục migration (`resolve_script_location`) theo `bundle_dir()` → `app_dir()` → CWD, chạy đúng với bản build Nuitka. Khi chạy bản đóng gói, `BaseAppSettings` đọc `.env` cạnh exe và `setup_logger` đặt thư mục log tương đối cạnh exe; chạy dev không đổi.
- Tag phát hành thư viện theo chuẩn `core_kit-vX.Y.Z` (tag `v0.2.0` cũ giữ nguyên).
- Ví dụ in tem hiệu chỉnh (`print_test_label.py`) chuyển sang `PCLXLRasterBuilder` với mặc định scale 1.0, shift 0 mm, không chọn khay, xoay 90 độ; bỏ đọc biến môi trường `PRINT_SCALE_X/Y`, `PRINT_SHIFT_X/Y`.

### Ngừng khuyến nghị (Deprecated)
- `PCL5RasterBuilder`: phát `DeprecationWarning` khi khởi tạo. PCL 5 không khai báo được khổ tùy chỉnh trên firmware Brother-family; dùng `PCLXLRasterBuilder` thay thế.

---

## [0.2.0] - 2026-10-29

### Đã thêm (Added)
- **Thiết bị in laser mạng PCL 5 (`core_kit.devices.printer_pcl`)**:
  - `PCL5RasterBuilder`: Hỗ trợ đóng gói lệnh in PCL 5 raster đồ họa kèm cấu hình trang PJL, tự động xoay, co giãn, bù lề cơ khí và hỗ trợ khổ tem tùy chỉnh (Short-Edge Feed).
  - `PCLNetworkPrinter`: Gửi trực tiếp luồng byte dữ liệu in qua TCP Socket (cổng 9100) mà không cần driver hệ điều hành.
- **Đầu dò trạng thái thiết bị ngoại vi (`StatusProbe` / `PJLStatusProbe`)**:
  - Giao diện trừu tượng và triển khai đầu dò trạng thái máy in qua lệnh PJL `@PJL INFO STATUS`.
  - Phân biệt rõ trạng thái lỗi kết nối mạng vật lý (`Printer Offline`) và trạng thái máy in đang bận hoặc lỗi phần cứng (`PrinterStatus`).
- **Quản lý phiên làm việc CSDL (`core_kit.database`)**:
  - Bổ sung context manager `session_scope` cho `DatabaseManager`, thuận tiện cho các ứng dụng Desktop (PySide6) và script CLI quản lý vòng đời session.
- **Máy quét mã nối tiếp (`SerialScannerReader`)**:
  - Quản lý đọc dữ liệu mã vạch từ cổng nối tiếp COM / RS-232 qua `pyserial`.

---

## [0.1.0] - 2026-10-14

### Đã thêm (Added)
- Khởi tạo nền tảng thư viện `core_kit` dùng chung cho Web (FastAPI) và Desktop (PySide6).
- Module cấu hình bảo mật `core_kit.config` với cơ chế giải mã tự động các biến môi trường mã hóa token `enc:...`.
- Module cơ sở dữ liệu `core_kit.database` dựa trên SQLAlchemy 2.0 và tích hợp quản lý migration tự động với Alembic.
- Module xác thực và mã hóa mật khẩu `core_kit.auth` (JWT + bcrypt).
- Module in tem nhãn nhiệt TSPL `TSPLBuilder`, `TSPLNetworkPrinter`.
- Công cụ CLI mã hóa biến môi trường `encrypt-env` (`core-kit-encrypt-env`).
