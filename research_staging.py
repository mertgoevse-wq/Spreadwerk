"""Own and audit the lifetime of downloaded historical archives."""

from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
import sys
from threading import Lock
from time import sleep
from uuid import uuid4


_RUN = re.compile(r"run-[0-9a-f]{32}")
_ARCHIVE = re.compile(r"archive-[0-9a-f]{32}\.csv\.gz")
_OWNER = "spreadwerk-archive-staging-v1"


class ResearchCancelled(RuntimeError):
    def __init__(self):
        super().__init__("Historisches Training wurde abgebrochen.")
        self.cleanup = None


def check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise ResearchCancelled()


def _link(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


@contextmanager
def _exclusive(path):
    with path.open("a+b") as stream:
        try:
            if sys.platform == "win32":
                import msvcrt

                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError("Ein historischer Trainingslauf verwendet diesen Datenordner bereits.") from exc
        yield


def _retry(operation):
    for delay in (0.02, 0.10, 0.25, 0):
        try:
            operation()
            return True
        except FileNotFoundError:
            return True
        except OSError:
            if delay:
                sleep(delay)
    return False


class ArchiveStaging:
    def __init__(self, base: Path):
        self.base = base / ".research-staging"
        self.archive_base = self.base
        external = os.environ.get("SPREADWERK_ARCHIVE_DIR")
        if external:
            root = Path(external).expanduser()
            if not root.is_absolute() or not root.is_dir():
                raise RuntimeError("SPREADWERK_ARCHIVE_DIR muss ein vorhandener absoluter Ordner sein.")
            workspace = os.path.normcase(str(base.resolve()))
            key = sha256(workspace.encode("utf-8")).hexdigest()[:24]
            self.archive_base = root / f"spreadwerk-staging-{key}"
        self.directory = self.archive_base / f"run-{uuid4().hex}"
        self.created = 0
        self.deleted = 0
        self.recovered = 0
        self.remaining = set()
        self.failed_paths = set()
        self.folder_removed = False
        self.lock = Lock()

    @contextmanager
    def _workspace(self, *, create):
        if _link(self.base):
            raise RuntimeError("Der Trainings-Zwischenordner darf keine Verknüpfung sein.")
        if create:
            self.base.mkdir(exist_ok=True)
        elif not self.base.exists():
            yield
            return
        lock_path = self.base / "research.lock"
        if _link(lock_path):
            raise RuntimeError("Die Trainings-Sperrdatei darf keine Verknüpfung sein.")
        with _exclusive(lock_path):
            if self.archive_base != self.base:
                if _link(self.archive_base):
                    raise RuntimeError("Der externe Trainings-Zwischenordner darf keine Verknüpfung sein.")
                if create:
                    self.archive_base.mkdir(exist_ok=True)
            for folder in dict.fromkeys((self.base, self.archive_base)):
                if folder.is_dir():
                    for candidate in folder.iterdir():
                        if _RUN.fullmatch(candidate.name) and not _link(candidate) and candidate.is_dir():
                            self._recover(candidate)
            yield

    def recover(self):
        with self._workspace(create=False):
            self.folder_removed = not self.failed_paths
        return self.audit()

    @contextmanager
    def run(self):
        with self._workspace(create=True):
            self.directory.mkdir()
            owner = self.directory / _OWNER
            try:
                owner.write_text(self.directory.name.removeprefix("run-"), encoding="ascii")
                yield self
            finally:
                for path in tuple(self.remaining):
                    if path.parent == self.directory:
                        self._delete(path)
                self.folder_removed = self._remove_folder(self.directory, owner)

    def _recover(self, directory):
        owner = directory / _OWNER
        if _link(owner) or not owner.is_file():
            return
        try:
            if owner.read_text(encoding="ascii") != directory.name.removeprefix("run-"):
                return
        except (OSError, UnicodeError):
            self.failed_paths.add(owner)
            return
        for candidate in directory.iterdir():
            if _ARCHIVE.fullmatch(candidate.name) and not _link(candidate) and candidate.is_file():
                if _retry(candidate.unlink):
                    self.recovered += 1
                else:
                    self.remaining.add(candidate)
                    self.failed_paths.add(candidate)
        self._remove_folder(directory, owner)

    def _remove_folder(self, directory, owner):
        # Preserve any unrecognized files or junctions, even in an abandoned run.
        if any(candidate != owner for candidate in directory.iterdir()):
            self.failed_paths.add(directory)
            return False
        if not _retry(owner.unlink):
            self.failed_paths.add(owner)
            return False
        if not _retry(directory.rmdir):
            self.failed_paths.add(directory)
            return False
        return True

    def _delete(self, path):
        removed = _retry(path.unlink)
        with self.lock:
            if removed:
                self.remaining.discard(path)
                self.failed_paths.discard(path)
                self.deleted += 1
            else:
                self.failed_paths.add(path)

    @contextmanager
    def archive(self):
        path = self.directory / f"archive-{uuid4().hex}.csv.gz"
        path.touch(exist_ok=False)
        with self.lock:
            self.created += 1
            self.remaining.add(path)
        try:
            yield path
        finally:
            self._delete(path)

    def audit(self):
        return {
            "created": self.created,
            "deleted": self.deleted,
            "recovered": self.recovered,
            "remaining": len(self.remaining),
            "folder_removed": self.folder_removed,
            "verified": not self.remaining and not self.failed_paths and self.folder_removed,
            "failed_paths": sorted(map(str, self.failed_paths)),
        }
