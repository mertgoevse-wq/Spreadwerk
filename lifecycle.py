"""Data lifecycle: manifests, safe cleanup, log rotation and SQLite backups.

Only explicitly classified temporary artefacts are removed. Databases, model
artefacts, paper/qualification histories, ledgers and configuration are
protected by both an allow-list and a hard deny-list.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from time import time

from research_staging import ArchiveStaging

MANAGED_DIRS = ("models", "autopilot", "backups", ".research-staging")
PROTECTED_SUFFIXES = frozenset({
    ".db", ".db-wal", ".db-shm", ".jsonl", ".toml", ".key", ".pem", ".pt", ".zip",
})
PROTECTED_NAMES = frozenset({
    "paper.db", "qualification-v1.db", "jobs.db", "provider_profiles.json",
    "research_report.json", "optimizer.json", "live_gate.json", "training_ledger.jsonl",
})
MODEL_SUFFIXES = frozenset({".lightgbm.txt", ".pt", ".zip"})
BACKUP_KEEP = 5
AUTOPILOT_KEEP_CYCLES = 100
AUTOPILOT_KEEP_HISTORY = 2000
LOG_LIMIT = 2 * 1024 * 1024
HASH_LIMIT = 8 * 1024 * 1024


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


def _sha256(path: Path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_protected(path: Path) -> bool:
    if path.name in PROTECTED_NAMES:
        return True
    if path.suffix.lower() in PROTECTED_SUFFIXES | MODEL_SUFFIXES:
        return True
    return "training_ledger" in path.name or "provider_profiles" in path.name


class Lifecycle:
    def __init__(self, data_dir: Path, *, quota_bytes=8 * 1024 ** 3):
        self.data_dir = Path(data_dir)
        self.quota_bytes = int(quota_bytes)
        self.manifest_path = self.data_dir / "lifecycle.json"

    def _classify(self, path: Path):
        relative = path.relative_to(self.data_dir).as_posix()
        if _is_protected(path):
            return "protected"
        if ".research-staging" in relative:
            return "staging"
        if relative.startswith("backups/"):
            return "backup"
        if relative.startswith("models/"):
            return "model"
        if path.suffix == ".log":
            return "log"
        if path.suffix == ".tmp":
            return "temporary"
        if relative.startswith("autopilot/"):
            return "report"
        if path.suffix == ".json":
            return "report"
        return "other"

    def _entries(self):
        entries = []
        for name in MANAGED_DIRS:
            base = self.data_dir / name
            if not base.is_dir():
                continue
            for path in base.rglob("*"):
                try:
                    if not path.is_file() or path.is_symlink():
                        continue
                    stat = path.stat()
                except OSError:
                    continue
                kind = self._classify(path)
                hashed = None
                if stat.st_size <= HASH_LIMIT and kind in ("temporary", "staging", "log"):
                    try:
                        hashed = _sha256(path)
                    except OSError:
                        hashed = None
                entries.append({
                    "path": path.relative_to(self.data_dir).as_posix(),
                    "class": kind,
                    "bytes": stat.st_size,
                    "modified": stat.st_mtime,
                    "sha256": hashed,
                    "protected": kind == "protected",
                })
        for name in ("paper.db", "qualification-v1.db", "research_report.json",
                     "optimizer.json", "live_gate.json", "provider_profiles.json"):
            path = self.data_dir / name
            if path.is_file():
                entries.append({
                    "path": name, "class": "protected", "bytes": path.stat().st_size,
                    "modified": path.stat().st_mtime, "sha256": None, "protected": True,
                })
        return sorted(entries, key=lambda item: item["path"])

    def scan(self):
        entries = self._entries()
        total = sum(item["bytes"] for item in entries)
        by_class = {}
        for item in entries:
            bucket = by_class.setdefault(item["class"], {"files": 0, "bytes": 0})
            bucket["files"] += 1
            bucket["bytes"] += item["bytes"]
        manifest = {
            "version": 1,
            "generated_at": _now_iso(),
            "root": str(self.data_dir),
            "total_bytes": total,
            "quota_bytes": self.quota_bytes,
            "quota_ok": total <= self.quota_bytes,
            "classes": by_class,
            "entries": entries,
        }
        self.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        pending = self.manifest_path.with_suffix(".tmp")
        pending.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        pending.replace(self.manifest_path)
        return manifest

    def _rotate_log(self, path: Path):
        try:
            if path.stat().st_size <= LOG_LIMIT:
                return None
            target = path.with_name(path.name + ".1")
            if target.exists():
                target.unlink()
            path.replace(target)
            path.touch()
            return {"path": path.relative_to(self.data_dir).as_posix(), "rotated_to": target.name}
        except OSError:
            return None

    def cleanup(self, *, staging_allowed=True, autopilot_keep=AUTOPILOT_KEEP_CYCLES,
                history_keep=AUTOPILOT_KEEP_HISTORY):
        deleted, skipped, rotated = [], [], []
        freed = 0
        models = self.data_dir / "models"
        if models.is_dir():
            for path in models.glob("*.log"):
                item = self._rotate_log(path)
                if item:
                    rotated.append(item)
        expiry = time() - 24 * 3600
        candidates = list(self.data_dir.glob("*.tmp"))
        for base in (models, self.data_dir / "autopilot"):
            if base.is_dir():
                candidates.extend(base.rglob("*.tmp"))
        for path in candidates:
            try:
                if not path.is_file() or path.is_symlink() or _is_protected(path):
                    continue
                if path.stat().st_mtime > expiry:
                    skipped.append({"path": str(path), "reason": "noch frisch"})
                    continue
                size = path.stat().st_size
                path.unlink()
                deleted.append(path.relative_to(self.data_dir).as_posix())
                freed += size
            except OSError:
                skipped.append({"path": str(path), "reason": "nicht löschbar"})
        cache = self.data_dir / "cache" / "router"
        if cache.is_dir():
            for path in cache.glob("*.json"):
                try:
                    if time() - path.stat().st_mtime > 7 * 86400:
                        size = path.stat().st_size
                        path.unlink()
                        deleted.append(path.relative_to(self.data_dir).as_posix())
                        freed += size
                except OSError:
                    pass
        if staging_allowed:
            try:
                staging = ArchiveStaging(self.data_dir).recover()
            except (RuntimeError, OSError):
                staging = {"skipped": "Staging-Lock ist belegt; laufender Job bleibt unangetastet."}
        else:
            staging = {"skipped": "Research aktiv; Staging bleibt unangetastet."}
        cycles = self.data_dir / "autopilot" / "cycles"
        if cycles.is_dir():
            reports = sorted(cycles.glob("*.json"), key=lambda item: item.stat().st_mtime)
            for path in reports[:-max(1, int(autopilot_keep))]:
                try:
                    size = path.stat().st_size
                    path.unlink()
                    deleted.append(path.relative_to(self.data_dir).as_posix())
                    freed += size
                except OSError:
                    pass
        history = self.data_dir / "autopilot" / "history.jsonl"
        if history.is_file() and history.stat().st_size > 0:
            try:
                lines = history.read_text(encoding="utf-8", errors="replace").splitlines()
                if len(lines) > max(1, int(history_keep)):
                    kept = lines[-max(1, int(history_keep)):]
                    pending = history.with_suffix(".tmp")
                    pending.write_text("\n".join(kept) + "\n", encoding="utf-8")
                    pending.replace(history)
                    rotated.append({"path": history.relative_to(self.data_dir).as_posix(),
                                    "kept_lines": len(kept)})
            except OSError:
                pass
        backup_dir = self.data_dir / "backups"
        if backup_dir.is_dir():
            for stem in ("paper", "qualification", "jobs"):
                files = sorted(backup_dir.glob(f"{stem}-*.db"), key=lambda item: item.stat().st_mtime)
                for path in files[:-BACKUP_KEEP]:
                    try:
                        size = path.stat().st_size
                        path.unlink()
                        deleted.append(path.relative_to(self.data_dir).as_posix())
                        freed += size
                    except OSError:
                        pass
        manifest = self.scan()
        return {
            "deleted": deleted,
            "rotated": rotated,
            "skipped": skipped[:20],
            "freed_bytes": freed,
            "staging": staging,
            "quota_ok": manifest["quota_ok"],
            "total_bytes": manifest["total_bytes"],
            "protected_verified": all(
                (self.data_dir / name).exists()
                for name in ("paper.db", "qualification-v1.db")
            ),
        }

    @staticmethod
    def _backup_sqlite(source: Path, target: Path):
        with closing(sqlite3.connect(source, timeout=15)) as src, closing(sqlite3.connect(target)) as dst:
            src.backup(dst)
        with closing(sqlite3.connect(target)) as check:
            result = check.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise ValueError(f"Backup-Integritätsprüfung fehlgeschlagen: {result}")
        return target.stat().st_size

    def backup(self):
        backup_dir = self.data_dir / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        created, failed = [], []
        for source, stem in (
            (self.data_dir / "paper.db", "paper"),
            (self.data_dir / "qualification-v1.db", "qualification"),
            (self.data_dir / "autopilot" / "jobs.db", "jobs"),
        ):
            if not source.is_file():
                continue
            target = backup_dir / f"{stem}-{stamp}.db"
            try:
                size = self._backup_sqlite(source, target)
                created.append({"path": target.relative_to(self.data_dir).as_posix(), "bytes": size})
            except (OSError, sqlite3.Error, ValueError) as exc:
                failed.append({"source": source.name, "error": str(exc)})
        return {"created": created, "failed": failed, "verified": not failed}

    def restore_test(self, relative_path: str):
        candidate = (self.data_dir / relative_path).resolve()
        try:
            candidate.relative_to(self.data_dir.resolve())
        except ValueError:
            raise ValueError("Backup liegt außerhalb des Datenordners.") from None
        if not candidate.is_file() or candidate.suffix != ".db":
            raise ValueError("Kein gültiges Backup.")
        with closing(sqlite3.connect(candidate)) as db:
            integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
            tables = [row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()]
        return {"path": relative_path, "integrity": integrity, "tables": tables,
                "restored": False, "note": "Nur Leseprüfung; laufende DBs bleiben unangetastet."}

    def snapshot(self):
        try:
            manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = None
        if manifest is None:
            return {"status": "unknown", "quota_bytes": self.quota_bytes}
        return {
            "status": "ok" if manifest.get("quota_ok") else "quota_exceeded",
            "total_bytes": manifest.get("total_bytes"),
            "quota_bytes": manifest.get("quota_bytes"),
            "classes": manifest.get("classes"),
            "generated_at": manifest.get("generated_at"),
        }
