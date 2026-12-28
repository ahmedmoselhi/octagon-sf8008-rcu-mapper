#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Self-contained, topology-bound kernel transaction capsule.

The boot loader reads only the uImage at offset zero.  The exact previous
kernel partition is compressed behind that image and described by a fixed
trailer at the end of the same partition.  No removable or rootfs-local
persistent storage is required.
"""
from __future__ import print_function

import hashlib
import json
import os
import struct
import tempfile
import zlib


FORMAT = "rfv2-kernel-capsule-v1"
MAGIC = b"RFV2KCAPSULE01!!"
TRAILER_SIZE = 4096
ALIGNMENT = 4096
CHUNK = 1024 * 1024


class CapsuleError(RuntimeError):
    pass


def _align(value, alignment=ALIGNMENT):
    return ((int(value) + alignment - 1) // alignment) * alignment


def _sha256(path, limit=None):
    digest = hashlib.sha256()
    left = limit
    with open(path, "rb", 0) as handle:
        while left is None or left > 0:
            size = CHUNK if left is None else min(CHUNK, left)
            block = handle.read(size)
            if not block:
                break
            digest.update(block)
            if left is not None:
                left -= len(block)
    return digest.hexdigest()


def _copy_exact(source, target, size):
    left = int(size)
    while left > 0:
        block = source.read(min(CHUNK, left))
        if not block:
            raise CapsuleError("eksik veri okundu")
        target.write(block)
        left -= len(block)


def _partition_size(device):
    try:
        name = os.path.basename(os.path.realpath(device))
        with open("/sys/class/block/%s/size" % name, "r") as handle:
            return int(handle.read().strip()) * 512
    except Exception:
        return os.path.getsize(device)


def _encode_trailer(metadata):
    raw = json.dumps(metadata, sort_keys=True, separators=(",", ":")).encode("utf-8")
    header = MAGIC + struct.pack(">I", len(raw)) + hashlib.sha256(raw).digest()
    if len(header) + len(raw) > TRAILER_SIZE:
        raise CapsuleError("çekirdek işlem kaydı bölüme sığmıyor")
    return header + raw + (b"\0" * (TRAILER_SIZE - len(header) - len(raw)))


def _compressed_owner_sha256(device, offset, size):
    digest = hashlib.sha256()
    with open(device, "rb", 0) as handle:
        handle.seek(offset)
        left = int(size)
        while left > 0:
            block = handle.read(min(CHUNK, left))
            if not block:
                return ""
            digest.update(block)
            left -= len(block)
    return digest.hexdigest()


def _compressed_owner_payload_valid(device, metadata):
    try:
        offset = int(metadata.get("owner_offset") or 0)
        size = int(metadata.get("owner_compressed_size") or 0)
        expected = str(metadata.get("owner_compressed_sha256") or "").lower()
    except (TypeError, ValueError):
        return False
    if offset < 64 or size <= 0 or not expected:
        return False
    return _compressed_owner_sha256(device, offset, size).lower() == expected


def read(device):
    capacity = _partition_size(device)
    if capacity <= TRAILER_SIZE:
        return None
    with open(device, "rb", 0) as handle:
        handle.seek(capacity - TRAILER_SIZE)
        trailer = handle.read(TRAILER_SIZE)
    if len(trailer) != TRAILER_SIZE or not trailer.startswith(MAGIC):
        return None
    base = len(MAGIC)
    length = struct.unpack(">I", trailer[base:base + 4])[0]
    expected = trailer[base + 4:base + 36]
    raw = trailer[base + 36:base + 36 + length]
    if length <= 0 or base + 36 + length > TRAILER_SIZE:
        raise CapsuleError("çekirdek işlem kapsülü uzunluğu geçersiz")
    if hashlib.sha256(raw).digest() != expected:
        raise CapsuleError("çekirdek işlem kapsülü metadata doğrulaması başarısız")
    value = json.loads(raw.decode("utf-8"))
    if not isinstance(value, dict) or value.get("format") != FORMAT:
        raise CapsuleError("çekirdek işlem kapsülü biçimi geçersiz")
    if int(value.get("capacity_bytes") or 0) != capacity:
        raise CapsuleError("çekirdek işlem kapsülü bölüm boyutu eşleşmiyor")
    offset = int(value.get("owner_offset") or 0)
    size = int(value.get("owner_compressed_size") or 0)
    if offset < 64 or size <= 0 or offset + size > capacity - TRAILER_SIZE:
        raise CapsuleError("çekirdek işlem kapsülü yerleşimi geçersiz")
    # A stale trailer can survive a later full/partial kernel write.  Metadata
    # alone is not proof that the compressed owner payload still exists.
    # Treat a payload-SHA mismatch as an inactive stale capsule so callers can
    # fall back to an exact topology-bound sidecar transaction without writing.
    if not _compressed_owner_payload_valid(device, value):
        return None
    return value


def extract_owner(device, output_path, metadata=None):
    metadata = metadata or read(device)
    if not metadata:
        raise CapsuleError("çekirdek işlem kapsülü bulunamadı")
    offset = int(metadata["owner_offset"])
    compressed_size = int(metadata["owner_compressed_size"])
    if not _compressed_owner_payload_valid(device, metadata):
        raise CapsuleError("sıkıştırılmış çekirdek yedeği SHA256 doğrulaması başarısız")
    compressed_digest = hashlib.sha256()
    decompressor = zlib.decompressobj()
    written = 0
    with open(device, "rb", 0) as source, open(output_path, "wb", 0) as output:
        source.seek(offset)
        left = compressed_size
        while left > 0:
            block = source.read(min(CHUNK, left))
            if not block:
                raise CapsuleError("sıkıştırılmış çekirdek yedeği eksik")
            compressed_digest.update(block)
            try:
                data = decompressor.decompress(block)
            except zlib.error as error:
                raise CapsuleError("sıkıştırılmış çekirdek yedeği açılamadı: %s" % error)
            if data:
                output.write(data)
                written += len(data)
            left -= len(block)
        try:
            data = decompressor.flush()
        except zlib.error as error:
            raise CapsuleError("sıkıştırılmış çekirdek yedeği tamamlanamadı: %s" % error)
        if data:
            output.write(data)
            written += len(data)
        output.flush()
        os.fsync(output.fileno())
    if compressed_digest.hexdigest() != metadata.get("owner_compressed_sha256"):
        raise CapsuleError("sıkıştırılmış çekirdek yedeği SHA256 doğrulaması başarısız")
    if written != int(metadata.get("owner_size") or 0):
        raise CapsuleError("özgün çekirdek yedeği boyutu eşleşmiyor")
    if _sha256(output_path, written) != metadata.get("owner_sha256"):
        raise CapsuleError("özgün çekirdek yedeği SHA256 doğrulaması başarısız")
    return metadata


def _compress_owner(owner_path, capacity, directory):
    fd, path = tempfile.mkstemp(prefix="rfv2-owner-kernel-", suffix=".z", dir=directory)
    os.close(fd)
    digest = hashlib.sha256()
    compressor = zlib.compressobj(9)
    written = 0
    try:
        with open(owner_path, "rb", 0) as source, open(path, "wb", 0) as output:
            left = capacity
            while left > 0:
                block = source.read(min(CHUNK, left))
                if not block:
                    raise CapsuleError("özgün kernel bölümü eksik okundu")
                digest.update(block)
                encoded = compressor.compress(block)
                if encoded:
                    output.write(encoded)
                    written += len(encoded)
                left -= len(block)
            encoded = compressor.flush()
            if encoded:
                output.write(encoded)
                written += len(encoded)
            output.flush()
            os.fsync(output.fileno())
        return path, written, digest.hexdigest(), _sha256(path, written)
    except Exception:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise


def create(device, temporary_kernel, temporary_size, metadata, workdir=None,
           owner_source=None):
    """Write a capsule and return its final metadata.

    OWNER_SOURCE may be an extracted earlier capsule.  Otherwise DEVICE is the
    verified owner partition.  A complete transient rollback copy is retained
    until write/readback verification has completed.
    """
    capacity = _partition_size(device)
    temporary_size = int(temporary_size)
    if temporary_size <= 64 or temporary_size > capacity - TRAILER_SIZE:
        raise CapsuleError("geçici çekirdek hedef bölüme sığmıyor")
    workdir = workdir or tempfile.gettempdir()
    owner_source = owner_source or device
    compressed = rollback = None
    try:
        compressed, compressed_size, owner_sha, compressed_sha = _compress_owner(
            owner_source, capacity, workdir)
        owner_offset = _align(temporary_size)
        if owner_offset + compressed_size > capacity - TRAILER_SIZE:
            raise CapsuleError(
                "Özgün ve geçici çekirdek aynı kernel bölümüne güvenli biçimde sığmıyor")
        result = dict(metadata or {})
        result.update({
            "format": FORMAT,
            "state": "temporary-active",
            "capacity_bytes": capacity,
            "temporary_size": temporary_size,
            "temporary_sha256": _sha256(temporary_kernel, temporary_size),
            "owner_offset": owner_offset,
            "owner_size": capacity,
            "owner_sha256": owner_sha,
            "owner_compression": "zlib-9",
            "owner_compressed_size": compressed_size,
            "owner_compressed_sha256": compressed_sha,
        })
        trailer = _encode_trailer(result)
        fd, rollback = tempfile.mkstemp(prefix="rfv2-kernel-rollback-", suffix=".bin", dir=workdir)
        os.close(fd)
        with open(device, "rb", 0) as source, open(rollback, "wb", 0) as output:
            _copy_exact(source, output, capacity)
            output.flush(); os.fsync(output.fileno())
        rollback_sha = _sha256(rollback, capacity)
        try:
            with open(device, "r+b", 0) as target:
                target.seek(0)
                with open(temporary_kernel, "rb", 0) as source:
                    _copy_exact(source, target, temporary_size)
                gap = owner_offset - temporary_size
                while gap > 0:
                    block = b"\0" * min(CHUNK, gap)
                    target.write(block); gap -= len(block)
                with open(compressed, "rb", 0) as source:
                    _copy_exact(source, target, compressed_size)
                target.seek(capacity - TRAILER_SIZE)
                target.write(trailer)
                target.flush(); os.fsync(target.fileno())
            checked = read(device)
            if checked != result:
                raise CapsuleError("çekirdek işlem kapsülü geri okuma doğrulaması başarısız")
            if _sha256(device, temporary_size) != result["temporary_sha256"]:
                raise CapsuleError("geçici çekirdek geri okuma doğrulaması başarısız")
            verify_path = rollback + ".owner-check"
            try:
                extract_owner(device, verify_path, checked)
                if _sha256(verify_path, capacity) != owner_sha:
                    raise CapsuleError("kapsül içindeki özgün çekirdek doğrulanamadı")
            finally:
                try: os.unlink(verify_path)
                except OSError: pass
            return result
        except Exception:
            with open(rollback, "rb", 0) as source, open(device, "r+b", 0) as target:
                target.seek(0); _copy_exact(source, target, capacity)
                target.flush(); os.fsync(target.fileno())
            if _sha256(device, capacity) != rollback_sha:
                raise CapsuleError("kernel yazma geri alma doğrulaması başarısız")
            raise
    finally:
        for path in (compressed, rollback):
            if path:
                try: os.unlink(path)
                except OSError: pass



def temporary_matches(device, metadata=None):
    """True only while DEVICE still contains this capsule's temp kernel.

    This is the ownership check that prevents a stale transaction from
    restoring old bytes after the user has installed a different image into
    the same eMMC slot.  It is read-only.
    """
    metadata = metadata or read(device)
    if not metadata:
        return False
    size = int(metadata.get("temporary_size") or 0)
    expected = str(metadata.get("temporary_sha256") or "").lower()
    if size <= 0 or not expected:
        return False
    return _sha256(device, size).lower() == expected


def restore_if_temporary(device, metadata=None, workdir=None):
    """Restore owner bytes only if the temporary kernel is still present.

    Returns restored metadata on success, False when the capsule is stale or
    no longer owns the partition.  A False result performs no write.
    """
    metadata = metadata or read(device)
    if not metadata or not temporary_matches(device, metadata):
        return False
    return restore(device, metadata, workdir)

def restore(device, metadata=None, workdir=None):
    metadata = metadata or read(device)
    if not metadata:
        return None
    capacity = int(metadata["capacity_bytes"])
    workdir = workdir or tempfile.gettempdir()
    fd, owner = tempfile.mkstemp(prefix="rfv2-owner-restore-", suffix=".bin", dir=workdir)
    os.close(fd)
    try:
        extract_owner(device, owner, metadata)
        with open(owner, "rb", 0) as source, open(device, "r+b", 0) as target:
            target.seek(0); _copy_exact(source, target, capacity)
            target.flush(); os.fsync(target.fileno())
        if _sha256(device, capacity) != metadata["owner_sha256"]:
            raise CapsuleError("özgün çekirdek geri yükleme doğrulaması başarısız")
        return metadata
    finally:
        try: os.unlink(owner)
        except OSError: pass


def selftest():
    directory = tempfile.mkdtemp(prefix="rfv2-kernel-capsule-test-")
    try:
        capacity = 4 * 1024 * 1024
        device = os.path.join(directory, "kernel.partition")
        temporary = os.path.join(directory, "temporary.kernel")
        owner = (b"OWNER-UIMAGE" * 65536)
        temp = (b"TEMP-UIMAGE" * 49152)
        with open(device, "wb") as handle:
            handle.write(owner); handle.write(b"\0" * (capacity - len(owner)))
        with open(temporary, "wb") as handle:
            handle.write(temp)
        before = _sha256(device, capacity)
        meta = create(device, temporary, len(temp), {"topology_id": "test"}, directory)
        assert read(device) == meta
        assert temporary_matches(device, meta) is True
        restored = restore_if_temporary(device, meta, directory)
        assert restored["topology_id"] == "test"
        assert _sha256(device, capacity) == before
        assert read(device) is None

        # Stale transaction safety: recreate the capsule, simulate a later
        # image/kernel install by changing the live prefix, then prove that
        # restore_if_temporary performs no write and preserves the new bytes.
        meta2 = create(device, temporary, len(temp), {"topology_id": "test-stale"}, directory)
        replacement = b"NEW-USER-KERNEL" * 4096
        with open(device, "r+b", 0) as target:
            target.seek(0); target.write(replacement); target.flush(); os.fsync(target.fileno())
        changed_before = _sha256(device, capacity)
        assert temporary_matches(device, meta2) is False
        assert restore_if_temporary(device, meta2, directory) is False
        assert _sha256(device, capacity) == changed_before
        return {"all_passed": True, "capacity": capacity,
                "temporary_size": len(temp),
                "compressed_owner_size": meta["owner_compressed_size"],
                "stale_restore_blocked": True}
    finally:
        import shutil
        shutil.rmtree(directory)


if __name__ == "__main__":
    print(json.dumps(selftest(), sort_keys=True))
