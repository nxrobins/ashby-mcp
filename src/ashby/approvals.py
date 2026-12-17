"""Out-of-band approval CLI and atomic one-use checks for MCP writes."""

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

from . import policy


def fingerprint(actor: str, name: str, arguments: dict, data: bytes | None) -> str:
    digest = hashlib.sha256(data).hexdigest() if data is not None else None
    encoded = json.dumps([actor, name, arguments, digest], sort_keys=True, allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _database() -> sqlite3.Connection:
    # The operator provisions a private directory outside any upload directory.
    path = Path(os.environ["ASHBY_APPROVAL_DB"])
    if not path.is_absolute():
        raise ValueError("ASHBY_APPROVAL_DB must be absolute")
    return sqlite3.connect(path, timeout=1)


def grant(key: str) -> None:
    with closing(_database()) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS approvals (digest TEXT PRIMARY KEY, expires REAL)")
        db.execute("DELETE FROM approvals WHERE expires <= ?", (time.time(),))
        db.execute("INSERT OR REPLACE INTO approvals VALUES (?,?)", (key, time.time() + 300))


def consume(key: str) -> bool:
    if not os.getenv("ASHBY_APPROVAL_DB"):
        return False
    try:
        with closing(_database()) as db, db:
            return (
                db.execute(
                    "DELETE FROM approvals WHERE digest=? AND expires>?", (key, time.time())
                ).rowcount
                == 1
            )
    except sqlite3.Error:
        return False


def main() -> None:
    """Trusted operator command. No approval operation is exposed through MCP."""
    from .tools import LOCAL_FILE_TOOLS, WRITE_TOOLS, validate_arguments

    parser = argparse.ArgumentParser(description="Authorize one exact write for five minutes")
    parser.add_argument("actor")
    parser.add_argument("tool", choices=sorted(WRITE_TOOLS))
    args = parser.parse_args()
    policy.validate_settings()
    if not os.getenv("ASHBY_APPROVAL_DB"):
        parser.error("Configure ASHBY_APPROVAL_DB first")
    values = json.load(sys.stdin)
    validate_arguments(args.tool, values)
    data = policy.read_upload(values["file_path"]) if args.tool in LOCAL_FILE_TOOLS else None
    key = fingerprint(args.actor, args.tool, values, data)
    # Read confirmation from the controlling terminal, never from the JSON input.
    with (
        open("/dev/tty", "w", encoding="utf-8") as tty,
        open("/dev/tty", encoding="utf-8") as reader,
    ):
        approval = {"actor": args.actor, "operation": args.tool, "arguments": values}
        if data is not None:
            approval["file_sha256"] = hashlib.sha256(data).hexdigest()
        tty.write(json.dumps(approval, indent=2) + "\nType APPROVE to authorize this write: ")
        tty.flush()
        if reader.readline().strip() != "APPROVE":
            parser.error("Approval cancelled")
    grant(key)
