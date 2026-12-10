"""Pydantic models for API requests and responses."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field, field_validator


HttpMethod = Literal["GET", "HEAD", "POST"]
MonitorStatus = Literal["up", "degraded", "down", "unknown"]
ChannelType = Literal["desktop", "webhook", "discord", "slack"]


def _validate_http_url(url: str) -> str:
    cleaned = url.strip()
    if not cleaned.startswith(("http://", "https://")):
        raise ValueError("URL must start with http:// or https://")
    return cleaned


class MonitorCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    url: str = Field(..., min_length=8, max_length=2048)
    method: HttpMethod = "GET"
    interval_seconds: int = Field(default=60, ge=5, le=86400)
    timeout_seconds: int = Field(default=10, ge=1, le=60)
    degraded_threshold_ms: int = Field(default=1500, ge=50, le=60000)
    expected_status: int = Field(default=200, ge=0, le=599)
    follow_redirects: bool = True
    keyword: str | None = Field(default=None, max_length=500)
    headers: dict[str, str] = Field(default_factory=dict)
    body: str | None = Field(default=None, max_length=10000)
    verify_ssl: bool = True
    is_paused: bool = False
    tags: list[str] = Field(default_factory=list)

    @field_validator("url")
    @classmethod
    def check_url(cls, value: str) -> str:
        return _validate_http_url(value)

    @field_validator("tags")
    @classmethod
    def normalize_tags(cls, value: list[str]) -> list[str]:
        return [t.strip() for t in value if t and t.strip()][:10]


class MonitorUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    url: str | None = Field(default=None, min_length=8, max_length=2048)
    method: HttpMethod | None = None
    interval_seconds: int | None = Field(default=None, ge=5, le=86400)
    timeout_seconds: int | None = Field(default=None, ge=1, le=60)
    degraded_threshold_ms: int | None = Field(default=None, ge=50, le=60000)
    expected_status: int | None = Field(default=None, ge=0, le=599)
    follow_redirects: bool | None = None
    keyword: str | None = Field(default=None, max_length=500)
    headers: dict[str, str] | None = None
    body: str | None = Field(default=None, max_length=10000)
    verify_ssl: bool | None = None
    is_paused: bool | None = None
    tags: list[str] | None = None

    @field_validator("url")
    @classmethod
    def check_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_http_url(value)


class CheckResultOut(BaseModel):
    id: int
    monitor_id: int
    checked_at: str
    status: MonitorStatus
    status_code: int | None = None
    response_time_ms: float
    dns_time_ms: float | None = None
    connect_time_ms: float | None = None
    tls_time_ms: float | None = None
    ttfb_time_ms: float | None = None
    transfer_time_ms: float | None = None
    content_length: int | None = None
    error_message: str | None = None
    ssl_days_remaining: int | None = None
    ssl_issuer: str | None = None
    ssl_subject: str | None = None
    ssl_expires_at: str | None = None
    redirect_count: int = 0
    final_url: str | None = None


class MonitorOut(BaseModel):
    id: int
    name: str
    url: str
    method: HttpMethod
    interval_seconds: int
    timeout_seconds: int
    degraded_threshold_ms: int
    expected_status: int
    follow_redirects: bool
    keyword: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    body: str | None = None
    verify_ssl: bool
    is_paused: bool
    tags: list[str] = Field(default_factory=list)
    created_at: str
    updated_at: str
    current_status: MonitorStatus = "unknown"
    last_checked_at: str | None = None
    last_response_time_ms: float | None = None
    last_status_code: int | None = None
    last_error: str | None = None
    ssl_days_remaining: int | None = None
    uptime_24h: float | None = None
    avg_response_24h: float | None = None
    recent_bars: list[dict] = Field(default_factory=list)


class IncidentOut(BaseModel):
    id: int
    monitor_id: int
    monitor_name: str | None = None
    monitor_url: str | None = None
    started_at: str
    resolved_at: str | None = None
    status: Literal["ongoing", "resolved"]
    cause: str | None = None
    duration_seconds: float | None = None
    acknowledged: bool = False


class AlertChannelCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    channel_type: ChannelType
    target: str = Field(..., min_length=1, max_length=2048)
    enabled: bool = True
    notify_on_down: bool = True
    notify_on_recovery: bool = True
    notify_on_degraded: bool = False


class AlertChannelUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    channel_type: ChannelType | None = None
    target: str | None = Field(default=None, min_length=1, max_length=2048)
    enabled: bool | None = None
    notify_on_down: bool | None = None
    notify_on_recovery: bool | None = None
    notify_on_degraded: bool | None = None


class AlertChannelOut(BaseModel):
    id: int
    name: str
    channel_type: ChannelType
    target: str
    enabled: bool
    notify_on_down: bool
    notify_on_recovery: bool
    notify_on_degraded: bool
    created_at: str


class SettingsUpdate(BaseModel):
    retention_days: int = Field(default=30, ge=1, le=365)
    ssl_warning_days: int = Field(default=14, ge=1, le=90)
