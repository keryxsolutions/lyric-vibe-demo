"""
LyricVibe Reference Metadata Writeback Module
Implements the managed [LV: ...] block logic from the QA plan (§3, §4).

Supports: MP3 (ID3v2.3/v2.4), M4A/MP4, FLAC, AIFF, WAV
"""

import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Optional

import mutagen
from mutagen.aiff import AIFF
from mutagen.flac import FLAC
from mutagen.id3 import ID3, ID3NoHeaderError, POPM, TXXX, COMM
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4
from mutagen.wave import WAVE

LV_OPEN = "[LV:"
LV_CLOSE = "]"
LV_RE = re.compile(r"\[LV:\s*(.*?)\s*\]", re.DOTALL)


class WriteTarget(str, Enum):
    COMMENT = "comment"
    GROUPING = "grouping"


class Format(str, Enum):
    MP3 = "mp3"
    M4A = "m4a"
    FLAC = "flac"
    AIFF = "aiff"
    WAV = "wav"


@dataclass
class WriteResult:
    success: bool
    field: str
    value_before: Optional[str]
    value_after: Optional[str]
    backup_path: Optional[str] = None
    error: Optional[str] = None
    verified: bool = False


@dataclass
class DryRunPreview:
    field: str
    current_value: Optional[str]
    proposed_value: Optional[str]
    action: str  # "insert" | "update" | "remove" | "noop"


class MetadataWriteback:
    def __init__(self, target_field: WriteTarget = WriteTarget.COMMENT, sep: str = " | ",
                 managed: bool = True):
        self.target_field = target_field
        self.sep = sep
        # managed=True (default): insert/update the [LV: ...] block. managed=False:
        # write the raw pipe-separated tags with no [LV:] wrapper (includeLvPrefix off).
        self.managed = managed

    @staticmethod
    def detect_format(path: str) -> Optional[Format]:
        ext = Path(path).suffix.lower()
        mapping = {".mp3": Format.MP3, ".m4a": Format.M4A, ".m4p": Format.M4A,
                    ".mp4": Format.M4A, ".flac": Format.FLAC, ".aiff": Format.AIFF,
                    ".aif": Format.AIFF, ".wav": Format.WAV}
        return mapping.get(ext)

    @staticmethod
    def open_file(path: str) -> Optional[mutagen.File]:
        try:
            return mutagen.File(path)
        except Exception:
            return None

    def _get_field_tag_keys(self, fmt: Format) -> tuple:
        if fmt == Format.MP3:
            if self.target_field == WriteTarget.COMMENT:
                return ("COMM:",)
            return ("TGRP:",)
        if fmt == Format.AIFF:
            if self.target_field == WriteTarget.COMMENT:
                return ("COMM:",)
            return ("TGRP:",)
        if fmt == Format.M4A:
            if self.target_field == WriteTarget.COMMENT:
                return ("\xa9cmt",)
            return ("\xa9grp",)
        if fmt == Format.FLAC:
            if self.target_field == WriteTarget.COMMENT:
                return ("comment",)
            return ("grouping",)
        if fmt == Format.WAV:
            if self.target_field == WriteTarget.COMMENT:
                return ("COMM:",)
            return ("TGRP:",)
        return ()

    def read_field(self, path: str) -> Optional[str]:
        fmt = self.detect_format(path)
        if fmt is None:
            return None
        mf = self.open_file(path)
        if mf is None or mf.tags is None:
            return None
        if fmt in (Format.MP3, Format.AIFF, Format.WAV):
            return self._read_id3_field(mf)
        elif fmt == Format.M4A:
            return self._read_mp4_field(mf)
        elif fmt == Format.FLAC:
            return self._read_vorbis_field(mf)
        return None

    def _read_id3_field(self, mf) -> Optional[str]:
        if self.target_field == WriteTarget.COMMENT:
            # Prefer COMM::eng (empty desc), then any other COMM
            for key in mf.tags:
                if key == "COMM::eng":
                    frame = mf.tags[key]
                    if hasattr(frame, "text") and frame.text:
                        return str(frame.text[0])
            for key in mf.tags:
                if key.startswith("COMM"):
                    frame = mf.tags[key]
                    if hasattr(frame, "text") and frame.text:
                        return str(frame.text[0])
            return None
        else:
            frame = mf.tags.get("TIT1")  # Content group description
            if frame and hasattr(frame, "text") and frame.text:
                return str(frame.text[0])
            return None

    def _id3_comment_key(self, mf) -> str:
        """Find the canonical COMM key for LV writes."""
        if "COMM::eng" in mf.tags:
            return "COMM::eng"
        for key in mf.tags:
            if key.startswith("COMM"):
                return key
        return "COMM::eng"

    def _read_mp4_field(self, mf) -> Optional[str]:
        key = "\xa9cmt" if self.target_field == WriteTarget.COMMENT else "\xa9grp"
        val = mf.tags.get(key)
        if val is not None:
            return str(val[0]) if isinstance(val, list) else str(val)
        return None

    def _read_vorbis_field(self, mf) -> Optional[str]:
        key = "comment" if self.target_field == WriteTarget.COMMENT else "grouping"
        val = mf.tags.get(key)
        if val is not None:
            return val[0] if isinstance(val, list) else val
        return None

    def _write_field(self, mf, fmt: Format, value: str):
        if fmt in (Format.MP3, Format.AIFF, Format.WAV):
            if self.target_field == WriteTarget.COMMENT:
                target_key = self._id3_comment_key(mf)
                if target_key in mf.tags:
                    mf.tags[target_key].text = [value]
                else:
                    mf.tags.add(COMM(encoding=3, text=[value], desc="", lang="eng"))
            else:
                from mutagen.id3 import TIT1
                tit1 = mf.tags.get("TIT1")
                if tit1:
                    tit1.text = [value]
                else:
                    mf.tags.add(TIT1(encoding=3, text=[value]))
        elif fmt == Format.M4A:
            key = "\xa9cmt" if self.target_field == WriteTarget.COMMENT else "\xa9grp"
            mf.tags[key] = [value]
        elif fmt == Format.FLAC:
            key = "comment" if self.target_field == WriteTarget.COMMENT else "grouping"
            mf.tags[key] = [value]

    def _has_lv_block(self, text: Optional[str]) -> bool:
        return text is not None and bool(LV_RE.search(text))

    def insert_lv_block(self, comment: Optional[str], tags: str) -> str:
        if self._has_lv_block(comment):
            raise ValueError("LV block already exists; use update instead")
        block = f"{LV_OPEN} {tags}{LV_CLOSE}"
        if comment is None or not comment.strip():
            return block
        return f"{block}{self.sep}{comment}"

    def update_lv_block(self, comment: str, new_tags: str) -> str:
        match = LV_RE.search(comment)
        if not match:
            raise ValueError("No LV block found")
        before = comment[: match.start()]
        after = comment[match.end():]
        before_clean = before.strip().strip("|").strip()
        after_clean = after.strip().strip("|").strip()
        new_block = f"{LV_OPEN} {new_tags}{LV_CLOSE}"
        parts = []
        if before_clean:
            parts.append(before_clean)
        parts.append(new_block)
        if after_clean:
            parts.append(after_clean)
        return self.sep.join(parts)

    def remove_lv_block(self, comment: str) -> str:
        match = LV_RE.search(comment)
        if not match:
            raise ValueError("No LV block found")
        before = comment[: match.start()].strip().strip("|").strip()
        after = comment[match.end():].strip().strip("|").strip()
        parts = [p for p in [before, after] if p]
        return self.sep.join(parts)

    def is_malformed(self, text: Optional[str]) -> bool:
        if text is None:
            return False
        if re.search(r"\[LV:", text) and not re.search(r"\[LV:.*?\]", text):
            return True
        blocks = LV_RE.findall(text)
        if len(blocks) > 1:
            return True
        return False

    def preview(self, path: str, tags: Optional[str] = None, remove: bool = False) -> DryRunPreview:
        current = self.read_field(path)
        if remove:
            if not self._has_lv_block(current):
                return DryRunPreview(
                    field=self.target_field.value,
                    current_value=current,
                    proposed_value=current,
                    action="noop",
                )
            proposed = self.remove_lv_block(current)
            return DryRunPreview(
                field=self.target_field.value,
                current_value=current,
                proposed_value=proposed,
                action="remove",
            )

        if tags is None:
            return DryRunPreview(
                field=self.target_field.value,
                current_value=current,
                proposed_value=current,
                action="noop",
            )

        if self.is_malformed(current):
            return DryRunPreview(
                field=self.target_field.value,
                current_value=current,
                proposed_value=None,
                action="error_malformed",
            )

        if self._has_lv_block(current):
            proposed = self.update_lv_block(current, tags)
            action = "update"
        else:
            proposed = self.insert_lv_block(current, tags)
            action = "insert"

        return DryRunPreview(
            field=self.target_field.value,
            current_value=current,
            proposed_value=proposed,
            action=action,
        )

    def _create_backup(self, path: str) -> str:
        backup_dir = Path(path).parent / ".lv_backups"
        backup_dir.mkdir(exist_ok=True)
        basename = Path(path).name
        h = hashlib.md5(Path(path).read_bytes()[:8192]).hexdigest()[:8]
        backup_path = backup_dir / f"{basename}.bak.{h}"
        shutil.copy2(path, str(backup_path))
        return str(backup_path)

    def write(
        self,
        path: str,
        tags: str,
        dry_run: bool = False,
        backup: bool = True,
    ) -> WriteResult:
        fmt = self.detect_format(path)
        if fmt is None:
            return WriteResult(False, self.target_field.value, None, None, error="Unsupported format")

        mf = self.open_file(path)
        if mf is None:
            return WriteResult(False, self.target_field.value, None, None, error="Cannot open file")

        if mf.tags is None:
            try:
                mf.add_tags()
            except Exception:
                return WriteResult(False, self.target_field.value, None, None, error="Cannot create tags")

        current = self.read_field(path)

        if self.is_malformed(current):
            return WriteResult(
                False, self.target_field.value, current, None,
                error="Malformed LV block detected; requires manual review",
            )

        if self.managed:
            if self._has_lv_block(current):
                new_value = self.update_lv_block(current, tags)
            else:
                new_value = self.insert_lv_block(current or "", tags)
            action = "update" if self._has_lv_block(current) else "insert"
        else:
            # includeLvPrefix off: write the raw pipe-separated tags (no [LV:] wrapper).
            new_value = tags
            action = "raw"

        preview = DryRunPreview(
            field=self.target_field.value,
            current_value=current,
            proposed_value=new_value,
            action=action,
        )

        if dry_run:
            return WriteResult(True, self.target_field.value, current, new_value, error="dry_run")

        backup_path = None
        if backup:
            backup_path = self._create_backup(path)

        self._write_field(mf, fmt, new_value)

        try:
            mf.save()
        except Exception as e:
            return WriteResult(False, self.target_field.value, current, new_value, backup_path=backup_path, error=str(e))

        verified = self._verify_write(path, new_value)

        return WriteResult(
            success=True,
            field=self.target_field.value,
            value_before=current,
            value_after=new_value,
            backup_path=backup_path,
            verified=verified,
        )

    def undo(self, path: str) -> WriteResult:
        backup_dir = Path(path).parent / ".lv_backups"
        if not backup_dir.exists():
            return WriteResult(False, self.target_field.value, None, None, error="No backup directory found")

        basename = Path(path).name
        candidates = sorted(backup_dir.glob(f"{basename}.bak.*"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not candidates:
            return WriteResult(False, self.target_field.value, None, None, error="No backup file found")

        backup_path = candidates[0]
        current_value = self.read_field(path)
        shutil.copy2(str(backup_path), path)

        restored_value = self.read_field(path)
        backup_path.unlink()

        return WriteResult(
            success=True,
            field=self.target_field.value,
            value_before=current_value,
            value_after=restored_value,
            backup_path=str(backup_path),
            verified=current_value != restored_value or current_value is None,
        )

    def remove(self, path: str, dry_run: bool = False, backup: bool = True) -> WriteResult:
        fmt = self.detect_format(path)
        if fmt is None:
            return WriteResult(False, self.target_field.value, None, None, error="Unsupported format")

        mf = self.open_file(path)
        if mf is None or mf.tags is None:
            return WriteResult(False, self.target_field.value, None, None, error="Cannot open file or no tags")

        current = self.read_field(path)
        if not self._has_lv_block(current):
            return WriteResult(False, self.target_field.value, current, current, error="No LV block to remove")

        new_value = self.remove_lv_block(current)

        if dry_run:
            return WriteResult(True, self.target_field.value, current, new_value, error="dry_run")

        backup_path = None
        if backup:
            backup_path = self._create_backup(path)

        self._write_field(mf, fmt, new_value)
        try:
            mf.save()
        except Exception as e:
            return WriteResult(False, self.target_field.value, current, new_value, backup_path=backup_path, error=str(e))

        verified = self._verify_write(path, new_value)
        return WriteResult(True, self.target_field.value, current, new_value, backup_path=backup_path, verified=verified)

    def _verify_write(self, path: str, expected: str) -> bool:
        actual = self.read_field(path)
        return actual == expected

    def has_artwork(self, path: str) -> bool:
        mf = self.open_file(path)
        if mf is None:
            return False
        if hasattr(mf, "pictures") and mf.pictures:
            return True
        if mf.tags:
            for k in mf.tags:
                if k in ("APIC:", "covr", "metadata_block_picture"):
                    return True
                if isinstance(k, str) and k.startswith("APIC"):
                    return True
        return False

    def get_all_tag_keys(self, path: str) -> list:
        mf = self.open_file(path)
        if mf is None or mf.tags is None:
            return []
        return list(mf.tags.keys())

    def file_hash(self, path: str) -> str:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                h.update(chunk)
        return h.hexdigest()


# ── Rating writeback (B1): POPM / \xa9rtg ────────────────────────────────────
# Star → raw value mappings (LOCKED per spec §4.x rating column + writeback).
POPM_STAR_TO_BYTE = {1: 20, 2: 64, 3: 128, 4: 196, 5: 255}   # MP3/AIFF/WAV (0-255)
MP4_STAR_TO_VALUE = {1: 20, 2: 40, 3: 60, 4: 80, 5: 100}     # M4A/MP4 (0-100)

# ID3 POPM (0-255) → 0-5 stars. Boundaries are the MIDPOINTS between the locked
# canonical write bytes (POPM_STAR_TO_BYTE), so the reader is SYMMETRIC with the
# writer: writing 4★ (byte 196) reads back as 4★. (The raw POPM byte is the
# spec's load-bearing assertion and uses the locked values; this reader is the
# symmetric counterpart to our writer.) Byte 0/1 = unset. The app's intake
# reader in scripts/build_matcher_corpus._popm_to_stars uses these SAME
# midpoint boundaries (aligned in task #15) so write→re-add round-trips.
_POPM_BYTE_RANGES = ((0, 1, 0), (2, 41, 1), (42, 95, 2), (96, 161, 3),
                     (162, 225, 4), (226, 255, 5))

# M4A/MP4 iTunes rating atom. The canonical 4-byte atom is `\xa9rtg`
# (b'\xa9rtg'). The spec/plan text `\xa9rtng` is a TYPO — 5 bytes is an invalid
# MP4 atom name (mutagen truncates it to `\xa9rtn`); `@vrt` is a second typo.
# We write `\xa9rtg` only.
MP4_RTNG_ATOM = "\xa9rtg"

# POPM email convention. mutagen.id3.POPM requires an `email`; the empty string
# "" yields the broadest interoperability (the "POPM:" account read by Traktor,
# Mixed In Key, and Windows Media Player). The raw-frame test inspects this
# exact frame. (Traktor writes its own email; we do not impersonate it.)
POPM_EMAIL = ""


def popm_byte_to_stars(b) -> Optional[int]:
    """ID3 POPM byte (0-255) → 1-5 stars, or None when unset (None / 0 / 1)."""
    if b is None:
        return None
    try:
        b = int(b)
    except (TypeError, ValueError):
        return None
    for lo, hi, stars in _POPM_BYTE_RANGES:
        if lo <= b <= hi:
            return stars if stars > 0 else None
    return None


class RatingWriter:
    """Writes/reads the star rating to raw tag frames (B1 / C-WRITEBACK).

    Format policy (spec §4.x rating column + writeback):
      * MP3/AIFF/WAV → ID3 ``POPM`` frame (byte 0-255, email=``""``). Star→byte
        is LOCKED: 1★=20, 2★=64, 3★=128, 4★=196, 5★=255. Unset (0) → DELETE the
        POPM frame. ID3 tags are reached via the file's ``.tags`` (MP3=ID3,
        AIFF=_IFFID3, WAV=_WaveID3 after ``add_tags()``).
      * M4A/MP4 → iTunes ``\\xa9rtg`` atom (0-100 proportional): 1★=20, 2★=40,
        3★=60, 4★=80, 5★=100. Unset → DELETE the atom. (``\\xa9rtng`` / ``@vrt``
        are typos and are NOT written.) mutagen 1.47 renders the unregistered
        ``\\xa9rtg`` atom as UTF-8 text, so the value is stored as its decimal
        string and parsed back to int on read — transparent to readers/tests.
      * FLAC → no standard POPM equivalent; rating is **DB-only**. ``write_rating``
        is a documented no-op (returns success); ``read_rating`` returns None.

    Output is verifiable by RAW frame/atom inspection — the tests open the file
    with raw mutagen and assert the POPM byte / ``\\xa9rtg`` value directly,
    rather than round-tripping through this reader alone.
    """

    def write_rating(self, path: str, stars: int) -> WriteResult:
        fmt = MetadataWriteback.detect_format(path)
        if fmt is None:
            return WriteResult(False, "rating", None, None, error="Unsupported format")
        if fmt == Format.FLAC:
            # DB-only: no file tag is written for FLAC (spec §4.x).
            return WriteResult(True, "rating", None, None, verified=False, error=None)
        if fmt == Format.M4A:
            return self._write_mp4(path, stars)
        return self._write_id3(path, stars)  # MP3 / AIFF / WAV

    def read_rating(self, path: str) -> Optional[int]:
        fmt = MetadataWriteback.detect_format(path)
        if fmt is None or fmt == Format.FLAC:
            return None
        mf = MetadataWriteback.open_file(path)
        if mf is None or getattr(mf, "tags", None) is None:
            return None
        if fmt == Format.M4A:
            v = mf.tags.get(MP4_RTNG_ATOM)
            if not v:
                return None
            try:
                val = int(v[0])
            except (TypeError, ValueError):
                return None
            if val <= 0:
                return None
            stars = int(round(val / 20))
            return stars if 1 <= stars <= 5 else None
        # ID3 POPM (MP3/AIFF/WAV)
        getall = getattr(mf.tags, "getall", None)
        frames = list(getall("POPM")) if callable(getall) else []
        if not frames:
            return None
        return popm_byte_to_stars(getattr(frames[0], "rating", None))

    def _write_id3(self, path: str, stars: int) -> WriteResult:
        mf = MetadataWriteback.open_file(path)
        if mf is None:
            return WriteResult(False, "rating", None, None, error="Cannot open file")
        if mf.tags is None:
            try:
                mf.add_tags()
            except Exception:
                return WriteResult(False, "rating", None, None, error="Cannot create tags")
        before = self.read_rating(path)
        if stars == 0:
            mf.tags.delall("POPM")
        else:
            byte = POPM_STAR_TO_BYTE.get(int(stars))
            if byte is None:
                return WriteResult(False, "rating", before, None, error=f"Invalid stars: {stars}")
            mf.tags.delall("POPM")  # one POPM frame per account; replace cleanly
            mf.tags.add(POPM(email=POPM_EMAIL, rating=byte, count=0))
        try:
            mf.save()
        except Exception as e:
            return WriteResult(False, "rating", before, None, error=str(e))
        after = self.read_rating(path)
        return WriteResult(True, "rating", before, stars, verified=(after == (stars or None)))

    def _write_mp4(self, path: str, stars: int) -> WriteResult:
        from mutagen.mp4 import MP4
        try:
            mf = MP4(path)
        except Exception:
            return WriteResult(False, "rating", None, None, error="Cannot open file")
        if mf.tags is None:
            try:
                mf.add_tags()
            except Exception:
                return WriteResult(False, "rating", None, None, error="Cannot create tags")
        before = self.read_rating(path)
        if stars == 0:
            if MP4_RTNG_ATOM in mf.tags:
                del mf.tags[MP4_RTNG_ATOM]
        else:
            val = MP4_STAR_TO_VALUE.get(int(stars))
            if val is None:
                return WriteResult(False, "rating", before, None, error=f"Invalid stars: {stars}")
            mf.tags[MP4_RTNG_ATOM] = [str(val)]  # text-rendered; parsed on read
        try:
            mf.save()
        except Exception as e:
            return WriteResult(False, "rating", before, None, error=str(e))
        after = self.read_rating(path)
        return WriteResult(True, "rating", before, stars, verified=(after == (stars or None)))
