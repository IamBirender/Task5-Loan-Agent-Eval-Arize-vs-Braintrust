"""Push the Braintrust scorers with zip paths Linux can import.

Braintrust's push command writes Windows paths with backslashes into the bundle.
The hosted runtime then fails with "No module named scoring.braintrust_scorers".
"""
import os
import sys
import zipfile

_relpath = os.path.relpath


def _posix_relpath(*args, **kwargs):
    return _relpath(*args, **kwargs).replace("\\", "/")


os.path.relpath = _posix_relpath

_write = zipfile.ZipFile.write


def _write_posix(self, filename, arcname=None, compress_type=None, compresslevel=None):
    if isinstance(arcname, str):
        arcname = arcname.replace("\\", "/")
    return _write(self, filename, arcname, compress_type=compress_type, compresslevel=compresslevel)


zipfile.ZipFile.write = _write_posix

from braintrust.cli.__main__ import main

sys.argv = [sys.argv[0], "push", "scoring/braintrust_scorers.py", "--if-exists", "replace"]
main()
