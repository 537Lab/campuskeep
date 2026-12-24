"""Bounded, stable byte snapshots: SQLite only ever opens the private copy."""
import contextlib
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import struct
import sys
import tempfile
import time

MAX_SNAPSHOT_BYTES = 512 * 1024 * 1024
SNAPSHOT_SECONDS = 30
QUERY_SECONDS = 20
QUERY_STEPS = 100_000_000
CHUNK_BYTES = 1024 * 1024
SUFFIXES = ('', '-wal', '-journal', '-shm')


def _signature(info):
    return tuple(getattr(info, key) for key in
                 ('st_dev', 'st_ino', 'st_mode', 'st_nlink', 'st_size', 'st_mtime_ns', 'st_ctime_ns'))


def _deadline(deadline):
    if time.monotonic() > deadline:
        raise ValueError('local_history_time_limit')


def _read_chunk(fd):
    return os.read(fd, CHUNK_BYTES)


def _digest(fd, deadline, destination=None):
    os.lseek(fd, 0, os.SEEK_SET)
    digest = hashlib.sha256()
    count = 0
    while True:
        _deadline(deadline)
        block = _read_chunk(fd)
        if not block:
            break
        count += len(block)
        if count > MAX_SNAPSHOT_BYTES:
            raise ValueError('local_history_size_limit')
        digest.update(block)
        if destination is not None:
            destination.write(block)
    return digest.digest()


def _validate_wal(path, deadline, shm_header):
    """SQLite may silently ignore a damaged WAL; reject invalid frames instead."""
    if not path.exists() or path.stat().st_size==0:return
    with path.open('rb') as stream:
        header=stream.read(32)
        if len(header)!=32:raise ValueError('local_history_corrupt_wal')
        magic,version,page_size=struct.unpack('>III',header[:12])
        if magic not in (0x377f0682,0x377f0683) or version!=3007000 or page_size<512 or page_size>65536 or page_size&(page_size-1):
            raise ValueError('local_history_corrupt_wal')
        endian='<' if magic==0x377f0682 else '>'
        def checksum(data,seed=(0,0)):
            first,second=seed
            for x,y in struct.iter_unpack(endian+'II',data):
                first=(first+x+second)&0xffffffff;second=(second+y+first)&0xffffffff
            return first,second
        seed=checksum(header[:24])
        if seed!=struct.unpack('>II',header[24:]):raise ValueError('local_history_corrupt_wal')
        # Stable wal-index headers independently bind the committed active prefix.
        # Without them, damaged current salts can imitate an older reused tail.
        if len(shm_header)!=96 or shm_header[:48]!=shm_header[48:]:
            raise ValueError('local_history_corrupt_wal_index')
        index_header=shm_header[:48]
        version,unused,change,initialized,big_end,page_encoded,mx_frame,n_page=struct.unpack('=III BB H II',index_header[:24])
        native='<' if struct.pack('=I',1)[0]==1 else '>'
        def index_checksum(data):
            first=second=0
            for x,y in struct.iter_unpack(native+'II',data):
                first=(first+x+second)&0xffffffff;second=(second+y+first)&0xffffffff
            return first,second
        if version!=3007000 or initialized!=1 or big_end!=(magic&1) or (65536 if page_encoded==1 else page_encoded)!=page_size or mx_frame<1 or n_page<1 or index_header[32:40]!=header[16:24] or index_checksum(index_header[:40])!=struct.unpack('=II',index_header[40:48]):
            raise ValueError('local_history_corrupt_wal_index')
        index=0;committed=False
        while True:
            _deadline(deadline)
            frame=stream.read(24)
            if not frame:break
            index+=1
            if len(frame)!=24:raise ValueError('local_history_corrupt_wal')
            if frame[8:16]!=header[16:24]:
                # RESTART reuses storage: a smaller new transaction leaves frames
                # from the preceding salt generation beyond its committed prefix.
                previous=(struct.unpack('>I',header[16:20])[0]-1)&0xffffffff
                if index>mx_frame and committed and struct.unpack('>I',frame[8:12])[0]==previous and frame[12:16]!=header[20:24]:break
                raise ValueError('local_history_corrupt_wal')
            page=stream.read(page_size)
            if len(page)!=page_size or struct.unpack('>I',frame[:4])[0]==0:
                raise ValueError('local_history_corrupt_wal')
            seed=checksum(page,checksum(frame[:8],seed))
            if seed!=struct.unpack('>II',frame[16:]):raise ValueError('local_history_corrupt_wal')
            commit_pages=struct.unpack('>I',frame[4:8])[0]
            if commit_pages:committed=True
            if index==mx_frame and (commit_pages!=n_page or seed!=struct.unpack('=II',index_header[24:32])):
                raise ValueError('local_history_corrupt_wal_index')
        if index<mx_frame:raise ValueError('local_history_corrupt_wal_index')


class _BoundedCursor:
    def __init__(self,cursor,guarded=False,description=None):
        self.cursor=cursor;self.rows=0;self.bytes=0;self.guarded=guarded
        self.description=description if description is not None else cursor.description
    def fetchone(self):
        row=self.cursor.fetchone()
        if row is None:return None
        if self.guarded:
            if row[-1]:raise ValueError('local_history_body_limit')
            row=row[:-1]
        self.rows+=1
        if self.rows>50_000:raise ValueError('local_history_record_limit')
        for value in row:
            if isinstance(value,(str,bytes)):
                amount=len(value.encode()) if isinstance(value,str) else len(value)
                if amount>8*1024*1024:raise ValueError('local_history_body_limit')
                self.bytes+=amount
        if self.bytes>64*1024*1024:raise ValueError('local_history_result_limit')
        return row
    def fetchall(self):return list(self)
    def __iter__(self):return self
    def __next__(self):
        row=self.fetchone()
        if row is None:raise StopIteration
        return row

class _BoundedConnection:
    def __init__(self,connection,deadline):self.connection=connection;self.deadline=deadline
    def execute(self,sql,parameters=()):
        if len(sql.encode())>64*1024:raise ValueError('local_history_sql_limit')
        statement=sql.strip().rstrip(';').strip()
        if statement.upper().startswith(('SELECT','WITH')):
            # SQLite checks field/row byte lengths before any payload crosses to
            # Python, including runtimes predating Connection.setlimit (3.11).
            source='('+statement+') AS "_history_source"'
            probe=self.connection.execute('SELECT * FROM '+source+' LIMIT 0',parameters)
            description=probe.description;probe.close()
            quoted=['"'+column[0].replace('"','""')+'"' for column in description]
            lengths=["CASE WHEN typeof("+name+") IN ('text','blob') THEN length(CAST("+name+" AS BLOB)) ELSE 0 END" for name in quoted]
            oversized='('+ '+'.join(lengths)+')>8388608'
            fields=['CASE WHEN '+oversized+' THEN NULL ELSE '+name+' END AS '+name for name in quoted]
            guarded='SELECT '+','.join(fields)+','+oversized+' FROM '+source
            return _BoundedCursor(self.connection.execute(guarded,parameters),True,description)
        # Only bounded, trusted metadata PRAGMAs are exposed through the facade.
        if statement.upper().startswith('PRAGMA'):
            if statement.lower() not in ('pragma quick_check','pragma quick_check(1)','pragma integrity_check(1)','pragma query_only'):
                raise ValueError('local_history_sql_unsafe')
        return _BoundedCursor(self.connection.execute(sql,parameters))
    def backup(self,target,*,pages=256,progress=None):
        """Read the private snapshot into the caller's disposable destination."""
        if not isinstance(pages,int) or not 1<=pages<=256:
            raise ValueError('local_history_backup_limit')
        def bounded_progress(status,remaining,total):
            _deadline(self.deadline)
            if progress is not None:progress(status,remaining,total)
        _deadline(self.deadline)
        self.connection.backup(target,pages=pages,progress=bounded_progress,sleep=0)



@contextlib.contextmanager
def history_snapshot(root):
    """Reject unsafe/drifting sources and resource exhaustion; never connect to source.

    All directory descriptors remain anchored and their parent bindings are checked.
    DB/WAL are copied in chunks. Journal and SHM are also held, hashed and rechecked;
    a nonempty rollback journal is busy. WAL recovery affects only the private copy.
    """
    root = Path(root).absolute()
    if '..' in root.parts:
        raise ValueError('local_history_unsafe')
    if sys.platform == 'win32':
        from platform_compat import verify_safe_tree_windows
        safe_root = verify_safe_tree_windows(root)
        deadline = time.monotonic() + SNAPSHOT_SECONDS

        def signatures():
            result = {}
            for suffix in SUFFIXES:
                path = verify_safe_tree_windows(safe_root / ('history.sqlite3' + suffix))
                try:
                    info = path.stat()
                except FileNotFoundError:
                    continue
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError('local_history_unsafe')
                result[path] = _signature(info)
            return result

        def digest(path):
            with path.open('rb') as stream:
                return _digest(stream.fileno(), deadline)

        before = signatures()
        src_db = safe_root / 'history.sqlite3'
        if src_db not in before:
            raise FileNotFoundError(str(src_db))
        if sum(sig[4] for sig in before.values()) > MAX_SNAPSHOT_BYTES:
            raise ValueError('local_history_size_limit')
        journal = safe_root / 'history.sqlite3-journal'
        if journal in before and before[journal][4]:
            raise ValueError('local_history_busy')
        with tempfile.TemporaryDirectory(prefix='campuskeep-history-') as temp:
            dest = Path(temp) / 'history.sqlite3'
            try:
                # Capture the whole generation before copying even the main DB.
                hashes = {path: digest(path) for path in before}
                if signatures() != before:
                    raise ValueError('local_history_changed')
                for path, expected in hashes.items():
                    copied = dest.with_name(path.name)
                    shutil.copy2(path, copied)
                    if digest(copied) != expected:
                        raise ValueError('local_history_changed')
                if any(digest(path) != expected for path, expected in hashes.items()) or signatures() != before:
                    raise ValueError('local_history_changed')
            except FileNotFoundError:
                raise ValueError('local_history_changed') from None
            shm = dest.with_name('history.sqlite3-shm')
            header = b''
            if shm.exists():
                with shm.open('rb') as stream:
                    header = stream.read(96)
            _validate_wal(dest.with_name('history.sqlite3-wal'), deadline, header)
            conn = sqlite3.connect(dest.as_uri() + '?mode=ro', uri=True, timeout=QUERY_SECONDS)
            try:
                yield conn
            finally:
                conn.close()
        return
    directories = []
    sources = []
    deadline = time.monotonic() + SNAPSHOT_SECONDS
    try:
        directories.append((os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW), None))
        for part in root.parts[1:]:
            fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                         dir_fd=directories[-1][0])
            directories.append((fd, part))
        parent = directories[-1][0]
        for suffix in SUFFIXES:
            name = 'history.sqlite3' + suffix
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            except FileNotFoundError:
                if not suffix:
                    raise
                sources.append((name, None, None))
                continue
            sources.append((name, fd, _signature(os.fstat(fd))))
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError('local_history_unsafe')
        total = sum(sig[4] for _, _, sig in sources if sig is not None)
        if total > MAX_SNAPSHOT_BYTES:
            raise ValueError('local_history_size_limit')
        if sources[2][2] is not None and sources[2][2][4]:
            raise ValueError('local_history_busy')

        def unchanged():
            _deadline(deadline)
            for i, (fd, name) in enumerate(directories[1:], 1):
                a = os.fstat(fd)
                b = os.stat(name, dir_fd=directories[i-1][0], follow_symlinks=False)
                if (a.st_dev, a.st_ino) != (b.st_dev, b.st_ino) or not stat.S_ISDIR(b.st_mode):
                    raise ValueError('local_history_changed')
            for name, fd, signature in sources:
                try:
                    current = os.stat(name, dir_fd=parent, follow_symlinks=False)
                except FileNotFoundError:
                    if fd is None:
                        continue
                    raise ValueError('local_history_changed') from None
                if fd is None or _signature(current) != signature or _signature(os.fstat(fd)) != signature:
                    raise ValueError('local_history_changed')

        unchanged()
        with tempfile.TemporaryDirectory(prefix='campuskeep-history-') as temp:
            # Main + WAL plus recovery scratch, with a reserve for other temp users.
            if shutil.disk_usage(temp).free < total * 3 + 16 * 1024 * 1024:
                raise ValueError('local_history_disk_limit')
            dest = Path(temp) / 'history.sqlite3'
            digests = []
            for index, (name, fd, signature) in enumerate(sources):
                if fd is None:
                    digests.append(None)
                    continue
                if index < 2:
                    out = os.open(str(dest) + SUFFIXES[index], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    with os.fdopen(out, 'wb') as stream:
                        digests.append(_digest(fd, deadline, stream))
                else:
                    digests.append(_digest(fd, deadline))
                unchanged()

            def revalidate():
                unchanged()
                for index, (_, fd, _) in enumerate(sources):
                    if fd is not None and _digest(fd, deadline) != digests[index]:
                        raise ValueError('local_history_changed')
                    unchanged()

            revalidate()
            _validate_wal(Path(str(dest)+'-wal'), deadline,
                          os.pread(sources[3][1],96,0) if sources[3][1] is not None else b'')
            c = sqlite3.connect(dest, timeout=0)
            try:
                # Python 3.9 has no setlimit: the facade also bounds SQL/results.
                if hasattr(c, 'setlimit'):
                    c.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 8 * 1024 * 1024)
                    c.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 64 * 1024)
                c.execute('PRAGMA cache_size=-4096')
                c.execute('PRAGMA temp_store=FILE')
                c.execute('PRAGMA mmap_size=0')
                c.execute('PRAGMA query_only=ON')
                query_deadline = time.monotonic() + QUERY_SECONDS
                steps = 0
                def progress():
                    nonlocal steps
                    steps += 1000
                    return int(steps > QUERY_STEPS or time.monotonic() > query_deadline)
                c.set_progress_handler(progress, 1000)
                if c.execute('PRAGMA quick_check(1)').fetchone() != ('ok',):
                    raise ValueError('local_history_corrupt')
                yield _BoundedConnection(c, deadline)
            finally:
                c.close()
            revalidate()
    finally:
        for _, fd, _ in sources:
            if fd is not None:
                os.close(fd)
        for fd, _ in reversed(directories):
            os.close(fd)
