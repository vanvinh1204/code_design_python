import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

try:
    import secrets

    from core_kit.auth import (
        AuthConfigError,
        AuthManager,
        InvalidTokenError,
        hash_password,
        verify_password,
    )

    print("=" * 50)
    print("TEST THỬ NGHIỆM: core_kit.auth")
    print("=" * 50)

    # 1. Thử nghiệm Hash và Verify mật khẩu
    raw_pass = "SecretPass#2026"
    print(f"1. Mật khẩu gốc           : {raw_pass}")
    hashed = hash_password(raw_pass)
    print(f"2. Chuỗi đã Hash (bcrypt) : {hashed}")

    check_ok = verify_password(raw_pass, hashed)
    check_fail = verify_password("SaiMatKhau", hashed)
    print(f"3. Kiểm tra pass đúng     : {'Chính xác' if check_ok else 'Lỗi'}")
    print(f"4. Kiểm tra pass sai      : {'Chính xác' if not check_fail else 'Lỗi'}")

    # 2. Khóa ký sai bị từ chối ngay lúc khởi tạo
    try:
        AuthManager("change-me")
    except AuthConfigError as e:
        print(f"5. Khóa ký mẫu bị từ chối : {e}")

    # 3. Phát và kiểm Access Token (Khóa ký thật lấy từ SECRET_KEY trong .env)
    auth = AuthManager(secrets.token_urlsafe(48), expire_minutes=60)
    issued = auth.issue_token(101)
    print(f"6. Access Token sinh ra   : {issued.token[:40]}...")
    print(f"7. Hết hạn lúc (UTC)      : {issued.expires_at.isoformat()}")
    print(f"8. Kiểm token -> sub      : {auth.verify_token(issued.token)}")

    try:
        auth.verify_token("token.hong.roi")
    except InvalidTokenError as e:
        print(f"9. Token hỏng bị từ chối  : {e.reason.value}")
    print("=" * 50)
    print("-> Hoàn tất test auth thành công!")

except ImportError as e:
    print(f"[LƯU Ý] Chưa cài thư viện cho Auth ({e}). Chạy: pip install core_kit[auth]")
