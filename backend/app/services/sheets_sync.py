"""Google Sheets sync engine: gdrive CLI adapter, diff/upsert, and two-tier background poller."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import shutil
import signal
import sqlite3
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from fastapi import FastAPI

from app.core.config import Settings
from app.core.errors import AppError
from app.core.time_utils import now_iso
from app.db.database import Database
from app.models.schemas import SyncRunDTO, SyncStatusResponse
from app.services.sheets_parser import ParsedExpense, SheetParseError, parse_workbook
from app.services.sse_hub import SSEHub

logger = logging.getLogger(__name__)

SOURCE_TYPE = "google_sheet"
RECENT_RUNS_LIMIT = 10
DEFAULT_INFO_TIMEOUT_SEC = 20.0
DEFAULT_EXPORT_TIMEOUT_SEC = 90.0
# Drive coalesces ``modifiedTime`` for ~24s after an edit, so even when the fast ``info`` check
# sees no change we still download the XLSX at least this often.
DEFAULT_FULL_EXPORT_INTERVAL_SEC = 60.0
SHEET_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,199}$")


class SyncError(Exception):
    """A sync attempt failed; existing data is retained."""


# ---------------------------------------------------------------------------
# gdrive CLI adapter
# ---------------------------------------------------------------------------
class DriveClient(Protocol):
    async def info(self, file_id: str) -> dict[str, Any]: ...

    async def export_xlsx(self, file_id: str, dest: Path) -> None: ...


async def _kill_process_group(proc: asyncio.subprocess.Process) -> None:
    if proc.returncode is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            with contextlib.suppress(ProcessLookupError, OSError):
                proc.kill()
    with contextlib.suppress(TimeoutError, ProcessLookupError, OSError, asyncio.CancelledError):
        await asyncio.wait_for(proc.wait(), timeout=1.0)


class GdriveCLI:
    """Thin async wrapper over ``gdrive readonly info|export`` (read-only commands only)."""

    def __init__(
        self,
        binary: str,
        info_timeout_sec: float = DEFAULT_INFO_TIMEOUT_SEC,
        export_timeout_sec: float = DEFAULT_EXPORT_TIMEOUT_SEC,
    ) -> None:
        self.binary = binary
        self.info_timeout_sec = info_timeout_sec
        self.export_timeout_sec = export_timeout_sec

    def _resolve(self) -> str:
        candidate = self.binary
        if os.sep in candidate:
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
        else:
            found = shutil.which(candidate)
            if found:
                return found
        raise SyncError(f"找不到 gdrive 執行檔：{self.binary}")

    async def _run(self, args: list[str], timeout: float) -> tuple[bytes, bytes]:
        binary = self._resolve()
        try:
            proc = await asyncio.create_subprocess_exec(
                binary,
                *args,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
        except OSError as exc:
            raise SyncError(f"無法啟動 gdrive：{exc}") from exc
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.CancelledError:
            await _kill_process_group(proc)
            raise
        except TimeoutError as exc:
            await _kill_process_group(proc)
            raise SyncError(f"gdrive 執行逾時（{timeout:g} 秒）") from exc
        except OSError as exc:
            await _kill_process_group(proc)
            raise SyncError(f"gdrive 執行失敗：{exc}") from exc
        # Reap any grandchild still holding the group.
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            os.killpg(proc.pid, signal.SIGKILL)
        if proc.returncode != 0:
            detail = (stderr or stdout).decode("utf-8", errors="replace").strip()[:500]
            raise SyncError(f"gdrive 回傳錯誤（代碼 {proc.returncode}）：{detail}")
        return stdout, stderr

    async def info(self, file_id: str) -> dict[str, Any]:
        import json

        stdout, _ = await self._run(
            ["readonly", "info", file_id, "--json"], self.info_timeout_sec
        )
        try:
            payload = json.loads(stdout.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise SyncError("gdrive info 輸出不是有效的 JSON") from exc
        if not isinstance(payload, dict):
            raise SyncError("gdrive info 輸出格式不正確")
        return payload

    async def export_xlsx(self, file_id: str, dest: Path) -> None:
        await self._run(
            ["readonly", "export", file_id, str(dest), "--format", "xlsx"],
            self.export_timeout_sec,
        )
        if not dest.is_file() or dest.stat().st_size == 0:
            raise SyncError("gdrive 匯出的 XLSX 檔案為空")


# ---------------------------------------------------------------------------
# Result types
# ---------------------------------------------------------------------------
@dataclass
class SyncOutcome:
    run: SyncRunDTO | None
    added_ids: list[int] = field(default_factory=list)
    updated_ids: list[int] = field(default_factory=list)
    deleted_ids: list[int] = field(default_factory=list)
    skipped: bool = False


@dataclass
class _Plan:
    inserts: list[ParsedExpense] = field(default_factory=list)
    updates: list[tuple[int, ParsedExpense]] = field(default_factory=list)
    revives: list[tuple[int, ParsedExpense]] = field(default_factory=list)
    deletes: list[int] = field(default_factory=list)
    renumber: list[tuple[int, int]] = field(default_factory=list)

    @property
    def has_changes(self) -> bool:
        return bool(self.inserts or self.updates or self.revives or self.deletes)


def _run_row_to_dto(row: sqlite3.Row) -> SyncRunDTO:
    return SyncRunDTO.model_validate(dict(row))


class SheetsSyncService:
    """Owns config, sync execution, run history, and the two-tier poller."""

    def __init__(
        self,
        db: Database,
        settings: Settings,
        hub: SSEHub,
        drive: DriveClient | None = None,
        full_export_interval_sec: float = DEFAULT_FULL_EXPORT_INTERVAL_SEC,
    ) -> None:
        self.db = db
        self.settings = settings
        self.hub = hub
        self.drive: DriveClient = drive if drive is not None else GdriveCLI(settings.gdrive_bin)
        self.full_export_interval_sec = full_export_interval_sec
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()
        self._last_export_monotonic: float | None = None
        self._first_poll = True

    # -- configuration ------------------------------------------------------
    def get_config(self) -> dict[str, Any]:
        s = self.settings
        return {
            "sheet_id": self.db.get_setting("sheet_id", s.sheet_id),
            "sheet_name": self.db.get_setting("sheet_name", ""),
            "target_tab": self.db.get_setting("target_tab", s.target_tab),
            "auto_sync_enabled": bool(self.db.get_setting("auto_sync_enabled", True)),
            "poll_interval_sec": int(
                self.db.get_setting("poll_interval_sec", s.poll_interval_sec)
            ),
        }

    def update_config(
        self,
        *,
        auto_sync_enabled: bool | None = None,
        poll_interval_sec: int | None = None,
        sheet_id: str | None = None,
        target_tab: str | None = None,
    ) -> None:
        if sheet_id is not None:
            sheet_id = sheet_id.strip()
            if not SHEET_ID_PATTERN.match(sheet_id):
                raise AppError(422, "INVALID_SHEET_ID", "試算表 ID 格式不正確")
        if target_tab is not None:
            target_tab = target_tab.strip()
            if not target_tab:
                raise AppError(422, "INVALID_TARGET_TAB", "分頁名稱不可為空白")
        old = self.get_config()
        with self.db.transaction() as conn:
            if auto_sync_enabled is not None:
                self.db.set_setting("auto_sync_enabled", bool(auto_sync_enabled), conn=conn)
            if poll_interval_sec is not None:
                self.db.set_setting("poll_interval_sec", int(poll_interval_sec), conn=conn)
            if sheet_id is not None:
                self.db.set_setting("sheet_id", sheet_id, conn=conn)
            if target_tab is not None:
                self.db.set_setting("target_tab", target_tab, conn=conn)
            if (sheet_id is not None and sheet_id != old["sheet_id"]) or (
                target_tab is not None and target_tab != old["target_tab"]
            ):
                # Source changed: forget the cached modifiedTime so the next poll re-downloads.
                self.db.set_setting("last_modified_time", None, conn=conn)
                self.db.set_setting("sheet_name", "", conn=conn)
        self._last_export_monotonic = None
        self._wake.set()

    # -- status -------------------------------------------------------------
    def get_status(self) -> SyncStatusResponse:
        cfg = self.get_config()
        rows = self.db.fetch_all(
            "SELECT * FROM sync_runs WHERE source_type = ? ORDER BY id DESC LIMIT ?",
            (SOURCE_TYPE, RECENT_RUNS_LIMIT),
        )
        runs = [_run_row_to_dto(r) for r in rows]
        total_row = self.db.fetch_one("SELECT COUNT(*) AS n FROM expenses WHERE is_deleted = 0")
        total = int(total_row["n"]) if total_row else 0
        last_error: str | None = None
        state = "idle"
        if self._lock.locked():
            state = "syncing"
        elif runs and runs[0].status == "error":
            state = "error"
            last_error = runs[0].error_message
        return SyncStatusResponse(
            sheet_id=cfg["sheet_id"],
            sheet_name=cfg["sheet_name"] or "",
            target_tab=cfg["target_tab"],
            auto_sync_enabled=cfg["auto_sync_enabled"],
            poll_interval_sec=cfg["poll_interval_sec"],
            state=state,
            last_sync_at=self.db.get_setting("last_sync_at"),
            last_modified_time=self.db.get_setting("last_modified_time"),
            total_expenses=total,
            last_error=last_error,
            recent_runs=runs,
        )

    # -- sync execution -----------------------------------------------------
    async def run_sync(self, trigger: str = "manual", force: bool = False) -> SyncOutcome:
        """Run one sync cycle. Auto runs skip if one is in flight; manual runs queue behind it."""
        if trigger == "auto" and self._lock.locked():
            return SyncOutcome(run=None, skipped=True)
        async with self._lock:
            return await self._run_locked(trigger, force)

    async def _run_locked(self, trigger: str, force: bool) -> SyncOutcome:
        import time

        started_at = now_iso()
        cfg = self.get_config()
        self.hub.publish("sync_started", {"trigger": trigger, "startedAt": started_at})
        remote_modified: str | None = None
        try:
            info = await self.drive.info(cfg["sheet_id"])
            remote_modified = info.get("modifiedTime") if isinstance(info, dict) else None
            sheet_name = info.get("name") if isinstance(info, dict) else None
            known_modified = self.db.get_setting("last_modified_time")
            now_mono = time.monotonic()
            export_due = (
                self._last_export_monotonic is None
                or now_mono - self._last_export_monotonic >= self.full_export_interval_sec
            )
            if (
                not force
                and trigger == "auto"
                and remote_modified is not None
                and remote_modified == known_modified
                and not export_due
            ):
                # Tier 1: cheap metadata check says nothing changed and no full export due.
                return await self._finish_no_change(trigger, started_at, remote_modified, False)

            with tempfile.TemporaryDirectory(prefix="sheet-sync-") as tmp:
                dest = Path(tmp) / "export.xlsx"
                await self.drive.export_xlsx(cfg["sheet_id"], dest)
                self._last_export_monotonic = time.monotonic()
                parsed = await asyncio.to_thread(parse_workbook, dest, cfg["target_tab"])

            plan = await asyncio.to_thread(self._build_plan, parsed.rows, force)
            if not plan.has_changes:
                if plan.renumber:
                    await asyncio.to_thread(self._apply_renumber, plan)
                if sheet_name:
                    self.db.set_setting("sheet_name", sheet_name)
                return await self._finish_no_change(
                    trigger, started_at, remote_modified, len(parsed.rows)
                )

            outcome = await asyncio.to_thread(
                self._apply_plan, plan, trigger, started_at, remote_modified, len(parsed.rows)
            )
            if sheet_name:
                self.db.set_setting("sheet_name", sheet_name)
            self._record_success(remote_modified)
            run = outcome.run
            assert run is not None
            self.hub.publish(
                "sync_completed",
                {
                    "runId": run.id,
                    "rowsTotal": run.rows_total,
                    "rowsAdded": run.rows_added,
                    "rowsUpdated": run.rows_updated,
                    "rowsDeleted": run.rows_deleted,
                    "addedIds": outcome.added_ids,
                    "updatedIds": outcome.updated_ids,
                    "deletedIds": outcome.deleted_ids,
                    "finishedAt": run.finished_at or now_iso(),
                },
            )
            return outcome
        except asyncio.CancelledError:
            raise
        except (SyncError, SheetParseError) as exc:
            return await self._finish_error(trigger, started_at, remote_modified, str(exc))
        except (sqlite3.Error, OSError, ValueError) as exc:
            logger.exception("Sheet sync failed unexpectedly")
            return await self._finish_error(
                trigger, started_at, remote_modified, f"同步時發生錯誤：{exc}"
            )

    def _record_success(self, remote_modified: str | None) -> None:
        self.db.set_setting("last_sync_at", now_iso())
        if remote_modified is not None:
            self.db.set_setting("last_modified_time", remote_modified)

    async def _finish_no_change(
        self,
        trigger: str,
        started_at: str,
        remote_modified: str | None,
        rows_total: int | bool,
    ) -> SyncOutcome:
        """Record a no_change outcome. Only manual/startup runs leave history rows."""
        self._record_success(remote_modified)
        total = 0 if isinstance(rows_total, bool) else int(rows_total)
        if trigger == "auto":
            self.hub.publish(
                "sync_completed",
                {
                    "runId": 0,
                    "rowsTotal": total,
                    "rowsAdded": 0,
                    "rowsUpdated": 0,
                    "rowsDeleted": 0,
                    "addedIds": [],
                    "updatedIds": [],
                    "deletedIds": [],
                    "finishedAt": now_iso(),
                },
            ) if False else None
            return SyncOutcome(run=None)
        finished = now_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO sync_runs (source_type, trigger, status, remote_modified_time,
                    rows_total, started_at, finished_at)
                VALUES (?, ?, 'no_change', ?, ?, ?, ?)
                """,
                (SOURCE_TYPE, trigger, remote_modified, total, started_at, finished),
            )
            run_id = int(cur.lastrowid or 0)
            row = conn.execute("SELECT * FROM sync_runs WHERE id = ?", (run_id,)).fetchone()
        run = _run_row_to_dto(row)
        self.hub.publish(
            "sync_completed",
            {
                "runId": run.id,
                "rowsTotal": total,
                "rowsAdded": 0,
                "rowsUpdated": 0,
                "rowsDeleted": 0,
                "addedIds": [],
                "updatedIds": [],
                "deletedIds": [],
                "finishedAt": finished,
            },
        )
        return SyncOutcome(run=run)

    async def _finish_error(
        self, trigger: str, started_at: str, remote_modified: str | None, message: str
    ) -> SyncOutcome:
        """Persist an error run (data retained). Repeated identical auto errors are coalesced."""
        occurred = now_iso()
        run_row = await asyncio.to_thread(
            self._store_error_run, trigger, started_at, remote_modified, message, occurred
        )
        self.hub.publish("sync_error", {"message": message, "occurredAt": occurred})
        return SyncOutcome(run=_run_row_to_dto(run_row))

    def _store_error_run(
        self,
        trigger: str,
        started_at: str,
        remote_modified: str | None,
        message: str,
        occurred: str,
    ) -> sqlite3.Row:
        with self.db.transaction() as conn:
            last = conn.execute(
                "SELECT * FROM sync_runs WHERE source_type = ? ORDER BY id DESC LIMIT 1",
                (SOURCE_TYPE,),
            ).fetchone()
            if (
                trigger == "auto"
                and last is not None
                and last["status"] == "error"
                and last["error_message"] == message
            ):
                conn.execute("UPDATE sync_runs SET finished_at = ? WHERE id = ?", (occurred, last["id"]))
                run_id = int(last["id"])
            else:
                cur = conn.execute(
                    """
                    INSERT INTO sync_runs (source_type, trigger, status, remote_modified_time,
                        error_message, started_at, finished_at)
                    VALUES (?, ?, 'error', ?, ?, ?, ?)
                    """,
                    (SOURCE_TYPE, trigger, remote_modified, message, started_at, occurred),
                )
                run_id = int(cur.lastrowid or 0)
            return conn.execute("SELECT * FROM sync_runs WHERE id = ?", (run_id,)).fetchone()

    # -- diff / upsert ------------------------------------------------------
    def _build_plan(self, rows: list[ParsedExpense], force: bool) -> _Plan:
        existing = {
            r["source_key"]: r
            for r in self.db.fetch_all(
                "SELECT id, source_key, sheet_row_number, content_hash, is_deleted FROM expenses"
            )
        }
        active = sum(1 for r in existing.values() if not r["is_deleted"])
        if not rows and active > 0 and not force:
            raise SyncError("試算表解析結果為空，已保留既有資料（如確定要清空請使用強制同步）")

        plan = _Plan()
        seen: set[str] = set()
        for parsed in rows:
            seen.add(parsed.source_key)
            row = existing.get(parsed.source_key)
            if row is None:
                plan.inserts.append(parsed)
            elif row["is_deleted"]:
                plan.revives.append((int(row["id"]), parsed))
            elif row["content_hash"] != parsed.content_hash:
                plan.updates.append((int(row["id"]), parsed))
            elif row["sheet_row_number"] != parsed.row_number:
                plan.renumber.append((int(row["id"]), parsed.row_number))
        for key, row in existing.items():
            if key not in seen and not row["is_deleted"]:
                plan.deletes.append(int(row["id"]))
        return plan

    def _apply_renumber(self, plan: _Plan) -> None:
        with self.db.transaction() as conn:
            conn.executemany(
                "UPDATE expenses SET sheet_row_number = ? WHERE id = ?",
                [(num, eid) for eid, num in plan.renumber],
            )

    def _apply_plan(
        self,
        plan: _Plan,
        trigger: str,
        started_at: str,
        remote_modified: str | None,
        rows_total: int,
    ) -> SyncOutcome:
        now = now_iso()
        added: list[int] = []
        updated: list[int] = []
        deleted: list[int] = []
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO sync_runs (source_type, trigger, status, remote_modified_time,
                    rows_total, started_at)
                VALUES (?, ?, 'running', ?, ?, ?)
                """,
                (SOURCE_TYPE, trigger, remote_modified, rows_total, started_at),
            )
            run_id = int(cur.lastrowid or 0)

            for p in plan.inserts:
                c = conn.execute(
                    """
                    INSERT INTO expenses (source_key, sheet_row_number, submitted_at,
                        expense_date, category, item, amount, payment_method, note,
                        content_hash, first_synced_at, last_synced_at, last_sync_run_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        p.source_key, p.row_number, p.submitted_at, p.expense_date, p.category,
                        p.item, p.amount, p.payment_method, p.note, p.content_hash, now, now,
                        run_id,
                    ),
                )
                added.append(int(c.lastrowid or 0))

            for expense_id, p in plan.revives + plan.updates:
                is_revive = (expense_id, p) in plan.revives
                old = conn.execute(
                    "SELECT amount, expense_date FROM expenses WHERE id = ?", (expense_id,)
                ).fetchone()
                has_links = (
                    conn.execute(
                        "SELECT 1 FROM reconciliations WHERE expense_id = ? LIMIT 1",
                        (expense_id,),
                    ).fetchone()
                    is not None
                )
                key_fields_changed = (
                    abs(float(old["amount"]) - p.amount) > 1e-9
                    or old["expense_date"] != p.expense_date
                )
                review_flag = 1 if (has_links and key_fields_changed) else 0
                # Reconciliation rows are never touched: links survive in-place edits.
                conn.execute(
                    """
                    UPDATE expenses SET sheet_row_number = ?, submitted_at = ?, expense_date = ?,
                        category = ?, item = ?, amount = ?, payment_method = ?, note = ?,
                        content_hash = ?, is_deleted = 0,
                        needs_review = MAX(needs_review, ?),
                        last_synced_at = ?, last_sync_run_id = ?
                    WHERE id = ?
                    """,
                    (
                        p.row_number, p.submitted_at, p.expense_date, p.category, p.item,
                        p.amount, p.payment_method, p.note, p.content_hash, review_flag, now,
                        run_id, expense_id,
                    ),
                )
                (added if is_revive else updated).append(expense_id)

            for expense_id in plan.deletes:
                conn.execute(
                    """
                    UPDATE expenses SET is_deleted = 1, last_synced_at = ?, last_sync_run_id = ?
                    WHERE id = ?
                    """,
                    (now, run_id, expense_id),
                )
                deleted.append(expense_id)

            for expense_id, num in plan.renumber:
                conn.execute(
                    "UPDATE expenses SET sheet_row_number = ? WHERE id = ?", (num, expense_id)
                )

            conn.execute(
                """
                UPDATE sync_runs SET status = 'success', rows_added = ?, rows_updated = ?,
                    rows_deleted = ?, finished_at = ? WHERE id = ?
                """,
                (len(added), len(updated), len(deleted), now_iso(), run_id),
            )
            row = conn.execute("SELECT * FROM sync_runs WHERE id = ?", (run_id,)).fetchone()
        return SyncOutcome(
            run=_run_row_to_dto(row),
            added_ids=added,
            updated_ids=updated,
            deleted_ids=deleted,
        )

    # -- poller -------------------------------------------------------------
    @property
    def poller_running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if self.poller_running:
            return
        self._first_poll = True
        self._task = asyncio.get_running_loop().create_task(
            self._poll_loop(), name="sheets-sync-poller"
        )

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task

    async def _poll_loop(self) -> None:
        while True:
            try:
                cfg = self.get_config()
                if cfg["auto_sync_enabled"]:
                    trigger = "startup" if self._first_poll else "auto"
                    self._first_poll = False
                    await self.run_sync(trigger)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - the poller must never die
                logger.exception("Unexpected poller failure")
            interval = max(1, int(self.get_config()["poll_interval_sec"]))
            self._wake.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=interval)


# ---------------------------------------------------------------------------
# App wiring helpers (used by routers and main.py lifespan hooks)
# ---------------------------------------------------------------------------
def get_hub(app: FastAPI) -> SSEHub:
    hub = getattr(app.state, "sse_hub", None)
    if hub is None:
        hub = SSEHub()
        app.state.sse_hub = hub
    return hub


def get_sync_service(app: FastAPI) -> SheetsSyncService:
    """Return the app-scoped service, creating it on demand.

    Tests can inject a fake drive via ``app.state.drive_client`` before first use.
    """
    service = getattr(app.state, "sheets_sync", None)
    if service is None:
        service = SheetsSyncService(
            app.state.db,
            app.state.settings,
            get_hub(app),
            drive=getattr(app.state, "drive_client", None),
            full_export_interval_sec=getattr(
                app.state, "full_export_interval_sec", DEFAULT_FULL_EXPORT_INTERVAL_SEC
            ),
        )
        app.state.sheets_sync = service
    return service


async def start_poller(app: FastAPI) -> None:
    get_sync_service(app).start()


async def stop_poller(app: FastAPI) -> None:
    service = getattr(app.state, "sheets_sync", None)
    if service is not None:
        await service.stop()
