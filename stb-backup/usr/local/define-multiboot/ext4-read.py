#!/usr/bin/env python3
"""Minimal read-only ext2/3/4 reader using the system libext2fs."""
from __future__ import print_function

import ctypes
import hashlib
import os
import sys


def fsencode(value):
    if hasattr(os, "fsencode"):
        return os.fsencode(value)
    return value.encode(sys.getfilesystemencoding() or "utf-8")


class Ext4Reader:
    def __init__(self, device):
        self.lib = ctypes.CDLL("libext2fs.so.2")
        self.fs = ctypes.c_void_p()
        self._configure()
        io_manager = ctypes.c_void_p.in_dll(
            self.lib, "unix_io_manager"
        ).value
        error = self.lib.ext2fs_open(
            fsencode(device),
            0,  # No EXT2_FLAG_RW: read-only.
            0,
            0,
            ctypes.c_void_p(io_manager),
            ctypes.byref(self.fs),
        )
        if error:
            raise OSError(error, "ext2fs_open failed")

    def _configure(self):
        lib = self.lib
        lib.ext2fs_open.argtypes = [
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        lib.ext2fs_open.restype = ctypes.c_long
        lib.ext2fs_close.argtypes = [ctypes.c_void_p]
        lib.ext2fs_close.restype = ctypes.c_long
        lib.ext2fs_namei.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_uint32,
            ctypes.c_char_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        lib.ext2fs_namei.restype = ctypes.c_long
        lib.ext2fs_file_open.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        lib.ext2fs_file_open.restype = ctypes.c_long
        lib.ext2fs_file_read.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.POINTER(ctypes.c_uint),
        ]
        lib.ext2fs_file_read.restype = ctypes.c_long
        lib.ext2fs_file_close.argtypes = [ctypes.c_void_p]
        lib.ext2fs_file_close.restype = ctypes.c_long

    def close(self):
        if self.fs:
            self.lib.ext2fs_close(self.fs)
            self.fs = ctypes.c_void_p()

    def inode(self, path):
        result = ctypes.c_uint32()
        clean = "/" + path.strip("/")
        error = self.lib.ext2fs_namei(
            self.fs,
            2,
            2,
            fsencode(clean),
            ctypes.byref(result),
        )
        if error:
            return None
        return result.value

    def exists(self, path):
        return self.inode(path) is not None

    def read(self, path, limit=65536):
        inode = self.inode(path)
        if inode is None:
            return None
        handle = ctypes.c_void_p()
        error = self.lib.ext2fs_file_open(
            self.fs, inode, 0, ctypes.byref(handle)
        )
        if error:
            return None
        try:
            chunks = []
            remaining = limit
            while remaining:
                wanted = min(4096, remaining)
                buffer = ctypes.create_string_buffer(wanted)
                got = ctypes.c_uint()
                error = self.lib.ext2fs_file_read(
                    handle, buffer, wanted, ctypes.byref(got)
                )
                if error or got.value == 0:
                    break
                chunks.append(buffer.raw[: got.value])
                remaining -= got.value
            return b"".join(chunks)
        finally:
            self.lib.ext2fs_file_close(handle)

    def __enter__(self):
        return self

    def __exit__(self, _type, _value, _traceback):
        self.close()


def clean_line(value):
    return (
        value.decode("utf-8", "replace")
        .replace(u"\ufeff", u"")
        .replace("\\n", "\n")
        .splitlines()[0]
        .strip()
        .strip('"')
    )


def image_name(reader, root):
    # Hardware identity keys (box_type, machine_name, ...) must never become
    # the visible image name. Prefer distro/os-release/issue explicitly and
    # keep the release visible so sibling eMMC images of the same family are
    # distinguishable even when the backing ext4 partition cannot be mounted.
    name = ""
    version = ""

    data = reader.read("%s/etc/image-version" % root, 32768)
    if data:
        text = data.decode("utf-8", "replace").replace(u"\ufeff", u"")
        values = {}
        for line in text.splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip('"')
        distro = values.get("distro", "").strip()
        mapping = {
            "openatv": "OpenATV",
            "openpli": "OpenPLi",
            "openbh": "OpenBH",
            "egami": "Egami",
            "opendroid": "OpenDroid",
            "pure2": "PurE2",
            "define": "Define",
        }
        if distro:
            name = mapping.get(distro.lower(), clean_line(distro.encode()))
        if not name:
            creator = values.get("creator", "").strip()
            if creator and not creator.lower().startswith(("box_type=", "machine_")):
                name = clean_line(creator.encode())
        for key in ("imageversion", "version", "imagebuild", "build"):
            value = values.get(key, "").strip()
            if value:
                version = clean_line(value.encode())
                break

    data = reader.read("%s/etc/os-release" % root, 32768)
    if data:
        text = data.decode("utf-8", "replace").replace(u"\ufeff", u"")
        values = {}
        for line in text.splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip('"')
        if not name:
            for key in ("PRETTY_NAME", "NAME"):
                value = values.get(key, "").strip()
                if value:
                    name = clean_line(value.encode())
                    break
        if not version:
            for key in ("VERSION_ID", "VERSION"):
                value = values.get(key, "").strip()
                if value:
                    version = clean_line(value.encode())
                    break

    if not name:
        data = reader.read("%s/etc/issue" % root, 32768)
        if data:
            value = clean_line(data)
            blocked = ("box_type=", "machine_name=", "machine_brand=", "machinemake=")
            if value and not value.lower().startswith(blocked):
                name = value

    if not name:
        name = "Bilinmeyen imaj / Unknown image"
    if version and version.lower() not in name.lower():
        name = "%s %s" % (name, version)
    return name



def image_identity(reader, root):
    for rel, limit in (("etc/image-version", 32768), ("etc/os-release", 32768), ("etc/issue", 32768)):
        data = reader.read("%s/%s" % (root, rel), limit)
        if data:
            return rel, hashlib.sha256(data).hexdigest()
    return "", ""


def probe(device, rootsubdir):
    root = rootsubdir.strip("/")
    with Ext4Reader(device) as reader:
        if reader.exists("%s/usr/bin/enigma2" % root):
            kind = "Enigma2"
        elif reader.exists("%s/usr/bin/bianbiang" % root):
            kind = "Define"
        else:
            kind = "Unknown"
        identity_source, identity_sha256 = image_identity(reader, root)
        print("TYPE=%s" % kind)
        print("NAME=%s" % image_name(reader, root))
        print("IDENTITY_SOURCE=%s" % identity_source)
        print("IDENTITY_SHA256=%s" % identity_sha256)
        manifest_path = "%s/etc/redflag/allinone-define.json" % root if root else "etc/redflag/allinone-define.json"
        print("ALLINONE=%s" % ("yes" if reader.exists(manifest_path) else "no"))
        return 0 if kind != "Unknown" else 3



def owner_identity(reader, root):
    root = root.strip('/')
    digest = hashlib.sha256()
    sources = []
    for rel, limit in (
        ("etc/image-version", 16 * 1024 * 1024),
        ("etc/os-release", 16 * 1024 * 1024),
        ("etc/issue", 16 * 1024 * 1024),
        ("usr/bin/enigma2", 16 * 1024 * 1024),
    ):
        path = "%s/%s" % (root, rel) if root else rel
        blob = reader.read(path, limit)
        if not blob:
            continue
        sources.append(rel)
        digest.update(rel.encode("utf-8") + b"\0" + blob + b"\0")
    if not sources:
        raise RuntimeError("owner identity unavailable")
    return sources, digest.hexdigest()


def owner_state(device, rootsubdir, releases):
    root = rootsubdir.strip('/')
    with Ext4Reader(device) as reader:
        sources, identity = owner_identity(reader, root)
        matches = []
        for release in releases:
            release = release.strip()
            if not release:
                continue
            path = "%s/lib/modules/%s" % (root, release) if root else "lib/modules/%s" % release
            if reader.exists(path):
                matches.append(release)
        print("IDENTITY_SOURCES=%s" % ",".join(sources))
        print("IDENTITY_SHA256=%s" % identity)
        print("MODULE_RELEASES=%s" % ",".join(matches))
        return 0


def allinone_manifest(device, rootsubdir):
    root = rootsubdir.strip('/')
    path = "%s/etc/redflag/allinone-define.json" % root if root else "etc/redflag/allinone-define.json"
    with Ext4Reader(device) as reader:
        data = reader.read(path, 262144)
        if not data:
            raise RuntimeError("allinone manifest missing")
        sys.stdout.write(data.decode("utf-8", "replace"))
        if not data.endswith(b"\n"):
            sys.stdout.write("\n")
        return 0

def main():
    try:
        if len(sys.argv) == 4 and sys.argv[1] == "probe":
            return probe(sys.argv[2], sys.argv[3])
        if len(sys.argv) == 5 and sys.argv[1] == "owner-state":
            releases = [x for x in sys.argv[4].split(',') if x]
            return owner_state(sys.argv[2], sys.argv[3], releases)
        if len(sys.argv) == 4 and sys.argv[1] == "allinone-manifest":
            return allinone_manifest(sys.argv[2], sys.argv[3])
        print("usage: ext4-read.py probe DEVICE ROOTSUBDIR | owner-state DEVICE ROOTSUBDIR RELEASE[,RELEASE...] | allinone-manifest DEVICE ROOTSUBDIR", file=sys.stderr)
        return 2
    except Exception as exc:
        print("ERROR=%s:%s" % (type(exc).__name__, exc), file=sys.stderr)
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
