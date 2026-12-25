"""Environment-driven configuration for local SQLite and AWS RDS/Lambda modes."""

import os
from urllib.parse import quote_plus

from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))


def _str_to_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def build_database_uri(use_aws: bool) -> str:
    """Build SQLAlchemy database URI for SQLite (local) or RDS MySQL (AWS)."""
    if use_aws:
        db_user = quote_plus(os.getenv("DB_USER", "admin"))
        db_pass = quote_plus(os.getenv("DB_PASS", ""))
        db_host = os.getenv("DB_HOST", "localhost").strip()
        db_port = os.getenv("DB_PORT", "3306").strip()
        db_name = os.getenv("DB_NAME", "classroom_quiz").strip()
        return (
            f"mysql+pymysql://{db_user}:{db_pass}@{db_host}:{db_port}/{db_name}"
            "?charset=utf8mb4"
        )
    default_sqlite = os.path.join(BASE_DIR, "local.db").replace("\\", "/")
    return os.getenv("DATABASE_URL", f"sqlite:///{default_sqlite}")


def build_config_from_env() -> dict:
    """Construct a fresh Flask config dictionary from current environment variables."""
    use_aws = _str_to_bool(os.getenv("USE_AWS"), default=False)
    engine_options = {"pool_pre_ping": True, "pool_recycle": 280} if use_aws else {}

    return {
        "USE_AWS": use_aws,
        "SECRET_KEY": os.getenv("SECRET_KEY", "dev-insecure-secret-key"),
        "HOST_PASSWORD": os.getenv("HOST_PASSWORD", "admin123"),
        "AWS_REGION": os.getenv("AWS_REGION", "us-east-1").strip() or "us-east-1",
        "LAMBDA_FUNCTION_NAME": os.getenv("LAMBDA_FUNCTION_NAME", "").strip(),
        "CLOUDFRONT_DOMAIN": os.getenv("CLOUDFRONT_DOMAIN", "").strip(),
        "LOCAL_REPORTS_DIR": os.path.join(BASE_DIR, "static", "reports"),
        "SQLALCHEMY_DATABASE_URI": build_database_uri(use_aws),
        "SQLALCHEMY_TRACK_MODIFICATIONS": False,
        "SQLALCHEMY_ENGINE_OPTIONS": engine_options,
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
    }


class Config:
    """Default configuration class reflecting the environment at import time."""

    _values = build_config_from_env()
    USE_AWS = _values["USE_AWS"]
    SECRET_KEY = _values["SECRET_KEY"]
    HOST_PASSWORD = _values["HOST_PASSWORD"]
    AWS_REGION = _values["AWS_REGION"]
    LAMBDA_FUNCTION_NAME = _values["LAMBDA_FUNCTION_NAME"]
    CLOUDFRONT_DOMAIN = _values["CLOUDFRONT_DOMAIN"]
    LOCAL_REPORTS_DIR = _values["LOCAL_REPORTS_DIR"]
    SQLALCHEMY_DATABASE_URI = _values["SQLALCHEMY_DATABASE_URI"]
    SQLALCHEMY_TRACK_MODIFICATIONS = _values["SQLALCHEMY_TRACK_MODIFICATIONS"]
    SQLALCHEMY_ENGINE_OPTIONS = _values["SQLALCHEMY_ENGINE_OPTIONS"]
    SESSION_COOKIE_HTTPONLY = _values["SESSION_COOKIE_HTTPONLY"]
    SESSION_COOKIE_SAMESITE = _values["SESSION_COOKIE_SAMESITE"]
