from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    s3_endpoint_url: str = ""
    s3_region: str = "us-east-1"
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_bucket: str = ""
    s3_prefix: str = ""

    deepseek_api_key: str = ""
    deepseek_api_base: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"

    scan_interval_seconds: int = 300
    data_dir: str = "/data"

    site_title: str = "408 知识可视化导航"
    site_subtitle: str = ""

    # ----- 留言墙 / 许愿墙 -----
    # 管理端 /wall/admin 的 Basic Auth；admin_password 留空则管理端禁用（返回 503）
    admin_user: str = "admin"
    admin_password: str = ""
    # 单条留言正文最大长度
    wall_max_len: int = 2000
    # 每 IP 限流：wall_rate_window_seconds 秒内最多 wall_rate_max 条
    wall_rate_window_seconds: int = 60
    wall_rate_max: int = 3


settings = Settings()
