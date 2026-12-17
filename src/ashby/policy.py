"""Access policy for the current MCP session and confined local uploads."""

import os
import stat
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
SENSITIVE = frozenset(
    {
        "list_candidate_client_info",
        "list_application_feedback",
        "list_users",
        "list_candidate_notes",
        "get_outreach_context",
    }
)
ADMIN_ONLY = {"anonymize_candidate", "create_custom_field", "list_candidate_client_info"}


@dataclass(frozen=True)
class Actor:
    name: str
    role: str


session_actor: ContextVar[Actor | None] = ContextVar("session_actor", default=None)


def actor() -> Actor:
    return session_actor.get() or (
        Actor("shared", "reporter") if is_http_transport() else Actor("local", "admin")
    )


def env_flag(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    if value.strip().lower() in {"1", "true", "yes", "on"}:
        return True
    if value.strip().lower() in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Invalid boolean for {name}")


def is_http_transport() -> bool:
    value = os.getenv("MCP_TRANSPORT", "stdio").strip().lower()
    if value not in {"http", "stdio"}:
        raise ValueError("MCP_TRANSPORT must be http or stdio")
    return value == "http"


def read_only_mode() -> bool:
    return env_flag("ASHBY_READ_ONLY", default=is_http_transport()) or actor().role == "reporter"


def upload_dir() -> str | None:
    return os.getenv("ASHBY_UPLOAD_DIR", "").strip() or None


def validate_settings() -> None:
    read_only_mode()
    if os.getenv("ASHBY_OUTPUT", "markdown").strip().lower() not in {"json", "markdown"}:
        raise ValueError("ASHBY_OUTPUT must be markdown or json")
    if db := os.getenv("ASHBY_APPROVAL_DB"):
        database = Path(db)
        if (
            not database.is_absolute()
            or not database.parent.is_dir()
            or database.is_symlink()
            or (database.exists() and not database.is_file())
        ):
            raise ValueError("ASHBY_APPROVAL_DB must be an absolute path in a private directory")
    if root := upload_dir():
        path = Path(root)
        if not path.is_absolute() or not path.is_dir() or path.resolve() == Path(path.anchor):
            raise ValueError("ASHBY_UPLOAD_DIR must be a dedicated absolute directory")
        if db and database.resolve().is_relative_to(path.resolve()):
            raise ValueError("The approval database must be outside ASHBY_UPLOAD_DIR")


def resolve_upload_path(path: str) -> str:
    root = upload_dir()
    if not root:
        raise PermissionError("Uploads require ASHBY_UPLOAD_DIR")
    base = os.path.realpath(root)
    target = os.path.realpath(os.path.join(base, path))
    if not Path(target).is_relative_to(base):
        raise PermissionError("File outside ASHBY_UPLOAD_DIR")
    return target


def read_upload(path: str) -> bytes:
    """Walk via directory FDs and snapshot bounded bytes for approval and upload."""
    target = Path(resolve_upload_path(path))
    if os.open not in os.supports_dir_fd or not hasattr(os, "O_NOFOLLOW"):
        raise PermissionError("Secure uploads unavailable on this platform")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    # Start at the filesystem root so even a replaced parent cannot redirect an open.
    fd = os.open(target.anchor, flags | os.O_DIRECTORY)
    try:
        for component in target.parts[1:-1]:
            child = os.open(component, flags | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        file_fd = os.open(target.name, flags, dir_fd=fd)
    finally:
        os.close(fd)
    try:
        meta = os.fstat(file_fd)
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_size > MAX_UPLOAD_BYTES:
            raise PermissionError("Expected a regular staged file up to 10 MiB")
        with os.fdopen(file_fd, "rb", closefd=False) as stream:
            data = stream.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise PermissionError("Upload too large")
        return data
    finally:
        os.close(file_fd)
