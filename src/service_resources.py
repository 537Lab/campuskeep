"""Identity of the frozen local service code and browser resources."""
import hashlib
from pathlib import Path


def resource_files(directory):
    directory = Path(directory)
    return {
        path.relative_to(directory).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(directory.rglob('*'))
        if path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc'
    }


def resource_digest(files):
    return hashlib.sha256(''.join(
        name + '\0' + files[name] + '\n' for name in sorted(files)
    ).encode('utf-8')).hexdigest()
