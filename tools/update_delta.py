"""Build direct Windows deltas or expand a verified one into a legacy patch ZIP."""
import ctypes as c
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import sys
import zipfile

EXE = "APtools.exe"
META = "_delta.json"
DATA = "_aptools.delta"
DELETE = "_delete.txt"
MAX_EXE = 256 << 20
# DELTA_FLAG_IGNORE_FILE_SIZE_LIMIT: allow buffers above MSDelta's 32 MiB default.
DELTA_FLAG_IGNORE_FILE_SIZE_LIMIT = 0x00020000


class Input(c.Structure):
    _fields_ = [("data", c.c_char_p), ("size", c.c_size_t), ("editable", c.c_int)]


class Output(c.Structure):
    _fields_ = [("data", c.c_void_p), ("size", c.c_size_t)]


def transform(source, payload, *, create):
    # RAW works even when the linker moves embedded web assets between builds.
    api = c.WinDLL("msdelta.dll", winmode=0x800, use_last_error=True)  # System32
    api.DeltaFree.argtypes = [c.c_void_p]
    args = Input(source, len(source), 0), Input(payload, len(payload), 0)
    out = Output()
    if create:
        api.CreateDeltaB.argtypes = [c.c_int64] * 3 + [Input] * 5 + [
            c.c_void_p, c.c_uint, c.POINTER(Output)]
        # MSDelta rejects source/target buffers over 32 MiB by default. The
        # executable has been larger since v0.2.11, so allow it explicitly;
        # applying the result still works without the flag on older clients.
        ok = api.CreateDeltaB(1, DELTA_FLAG_IGNORE_FILE_SIZE_LIMIT, 0, *args, Input(), Input(), Input(), None, 0, c.byref(out))
    else:
        api.ApplyDeltaB.argtypes = [c.c_int64, Input, Input, c.POINTER(Output)]
        # APtools.exe exceeds MSDelta's 32 MiB default limit; try with IGNORE_FILE_SIZE_LIMIT
        # first and fall back to flags=0 for older Windows builds that reject the flag on apply.
        ok = api.ApplyDeltaB(DELTA_FLAG_IGNORE_FILE_SIZE_LIMIT, *args, c.byref(out))
        if not ok:
            ok = api.ApplyDeltaB(0, *args, c.byref(out))
    if not ok:
        raise c.WinError(c.get_last_error())
    try:
        if not 0 < out.size <= MAX_EXE:
            raise ValueError("invalid delta output size")
        return c.string_at(out.data, out.size)
    finally:
        api.DeltaFree(out.data)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def safe_name(name):
    name = name.replace("\\", "/")
    if (PureWindowsPath(name).anchor or ":" in name or any(ord(k) < 32 for k in name)
            or any(not part or part.endswith((" ", ".")) or part.startswith(" ")
                   for part in name.split("/"))):
        raise ValueError("unsafe patch path")
    return name


def entries(archive):
    files = {}
    seen = set()
    for info in archive.infolist():
        if info.is_dir():
            continue
        name = safe_name(info.filename)
        if name.casefold() in seen:
            raise ValueError("duplicate path")
        files[name] = info
        seen.add(name.casefold())
    return files


def build(old, new, output):
    with zipfile.ZipFile(old) as before, zipfile.ZipFile(new) as after:
        base, target = entries(before), entries(after)
        if {META, DATA, DELETE} & target.keys():
            raise ValueError("reserved delta name")
        src, dst = before.read(base[EXE]), after.read(target[EXE])
        delta = transform(src, dst, create=True)
        if transform(src, delta, create=False) != dst:
            raise ValueError("delta round trip failed")
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as patch:
            patch.writestr(META, json.dumps({"source": sha(src), "target": sha(dst)}))
            patch.writestr(DATA, delta)
            for name, info in target.items():
                if name == EXE:
                    continue
                if name in base and info.file_size == base[name].file_size and info.CRC == base[name].CRC:
                    with before.open(base[name]) as a, after.open(info) as b:
                        if hashlib.file_digest(a, "sha256").digest() == hashlib.file_digest(b, "sha256").digest():
                            continue
                patch.writestr(name, after.read(info))
            removed = sorted(base.keys() - target.keys())
            if removed:
                patch.writestr(DELETE, "\r\n".join(removed) + "\r\n")


def expand(executable, package, output, expected):
    # Verify and reconstruct before APtools exits. Never execute code from the ZIP.
    with open(package, "rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError("package hash mismatch")
        stream.seek(0)
        with zipfile.ZipFile(stream) as patch:
            files = entries(patch)
            if any(n.casefold() == EXE.casefold() for n in files):
                raise ValueError("unexpected executable")
            if files[META].file_size > 4096 or files[DATA].file_size > MAX_EXE:
                raise ValueError("invalid delta")
            meta = json.loads(patch.read(files[META]))
            src = Path(executable).read_bytes()
            if sha(src) != meta["source"]:
                raise ValueError("installed executable differs from base")
            dst = transform(src, patch.read(files[DATA]), create=False)
            if sha(dst) != meta["target"]:
                raise ValueError("reconstructed executable hash mismatch")
            # The installer already understands flat ZIPs. Store without recompression.
            temp = Path(str(output) + ".part")
            try:
                with zipfile.ZipFile(temp, "w") as ready:
                    ready.writestr(EXE, dst)
                    for name, info in files.items():
                        if name in (META, DATA):
                            continue
                        data = patch.read(info)
                        if name == DELETE:
                            for line in data.decode("utf-8-sig").splitlines():
                                if safe_name(line).casefold() == EXE.casefold():
                                    raise ValueError("invalid deletion")
                        ready.writestr(name, data)
                os.replace(temp, output)
            finally:
                temp.unlink(missing_ok=True)


if __name__ == "__main__":
    if sys.argv[1] == "build":
        build(*sys.argv[2:])
    elif sys.argv[1] == "expand":
        expand(*sys.argv[2:])
    else:
        raise ValueError("unknown operation")
