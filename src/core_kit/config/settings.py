from typing import Any
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from core_kit.config.vault import vault, ConfigVault
from core_kit.utils.paths import app_dir, is_packaged


def default_env_file() -> str:
    """File .env mặc định: tương đối theo CWD khi chạy dev, nằm cạnh exe khi chạy bản đóng gói."""
    return str(app_dir() / ".env") if is_packaged() else ".env"


def _decrypt_config_values(data: Any) -> Any:
    """[Tương thích ngược] Giải mã đệ quy mapping qua ConfigVault."""
    return vault.decrypt_mapping(data)


class BaseAppSettings(BaseSettings):
    """
    Lớp cấu hình cơ sở đọc từ file .env và biến môi trường.
    Tự động giải mã (auto-decrypt) trong suốt mọi giá trị chứa token enc: qua ConfigVault.
    """
    app_name: str = Field(default="MyApplication", description="Tên ứng dụng")
    env: str = Field(default="development", description="Môi trường: development, production, test")
    debug: bool = Field(default=True, description="Chế độ debug")

    # Cấu hình Database
    database_url: str = Field(
        default="sqlite:///./app.db",
        description="Đường dẫn kết nối Database (sqlite, postgresql, mysql,...)"
    )

    # Cấu hình API Server
    api_host: str = Field(default="0.0.0.0", description="Host lắng nghe của FastAPI")
    api_port: int = Field(default=8000, description="Port lắng nghe của FastAPI")
    api_base_url: str = Field(default="http://localhost:8000", description="Base URL cho client kết nối")

    # Cấu hình Bảo mật & Token
    # Không có mặc định: app `service` thiếu SECRET_KEY bị AuthManager chặn lúc khởi động.
    secret_key: str | None = Field(default=None, description="Khóa ký Access Token (tối thiểu 32 ký tự)")
    access_token_expire_minutes: int = Field(default=720, description="Thời hạn Access Token (phút, 1-1440)")
    cookie_secure: bool = Field(default=False, description="Đặt cờ Secure cho cookie access_token (app chạy sau HTTPS)")

    # Cấu hình Logging
    log_level: str = Field(default="INFO", description="Mức độ log: DEBUG, INFO, WARNING, ERROR")
    log_dir: str = Field(default="logs", description="Thư mục lưu trữ file log")

    # Cấu hình Thiết bị ngoại vi
    serial_port: str = Field(default="COM1", description="Cổng COM mặc định cho thiết bị/máy in")
    serial_baudrate: int = Field(default=9600, description="Tốc độ Baudrate của cổng Serial")

    model_config = SettingsConfigDict(
        env_file=default_env_file(),
        env_file_encoding="utf-8",
        extra="ignore"
    )

    @model_validator(mode="before")
    @classmethod
    def auto_decrypt_env_fields(cls, values: Any) -> Any:
        """Bộ lọc tự động giải mã các trường cấu hình được mã hóa bằng Fernet qua ConfigVault."""
        return vault.decrypt_mapping(values)
