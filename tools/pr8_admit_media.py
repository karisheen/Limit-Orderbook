#!/usr/bin/env python3
"""Offline, fail-closed admission of owner-selected controlled screenshot pixels.

No application imports, shell commands, capture, OCR service, or release authority.
The private selection format and publication procedure are in retention.md.
"""

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import struct
import sys
import unicodedata
import zlib


SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_FILE = 32 * 1024 * 1024
MAX_PIXELS = 8_000_000
MAX_DIMENSION = 8192
MAX_IMAGES = 12
MAX_PACKET_PIXELS = 24_000_000
MAX_PACKET_BYTES = 96 * 1024 * 1024
MAX_TEXT = 1024 * 1024
MAX_REGIONS = 128
HASH = re.compile(r"[0-9a-f]{64}\Z")
BASENAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
REVIEW = {
    "real_capture",
    "controlled_only",
    "no_receipt_code",
    "privacy_reviewed",
    "analytical_regions_complete",
}


class AdmissionError(ValueError):
    """A private input failed admission; messages never contain input text or paths."""


@dataclass(frozen=True)
class Image:
    width: int
    height: int
    channels: int
    pixels: bytes


def require(condition, message):
    if not condition:
        raise AdmissionError(message)


def decode_png(data):
    """Decode bounded, opaque 8-bit RGB/RGBA PNGs; reject unreviewed metadata."""
    require(
        len(data) <= MAX_FILE and data.startswith(SIGNATURE),
        "PNG signature or byte budget",
    )
    offset = len(SIGNATURE)
    seen = set()
    compressed = bytearray()
    image_header = None
    ended = False
    idat_closed = False
    chunks = 0
    while offset < len(data):
        chunks += 1
        require(
            chunks <= 256 and offset + 12 <= len(data), "PNG chunk budget or truncation"
        )
        length = struct.unpack_from(">I", data, offset)[0]
        kind = data[offset + 4 : offset + 8]
        end = offset + 12 + length
        require(end <= len(data), "PNG truncated chunk")
        payload = memoryview(data)[offset + 8 : end - 4]
        checksum = zlib.crc32(payload, zlib.crc32(kind)) & 0xFFFFFFFF
        require(
            checksum == struct.unpack_from(">I", data, end - 4)[0], "PNG CRC mismatch"
        )
        require(
            kind in {b"IHDR", b"IDAT", b"IEND", b"sRGB", b"gAMA", b"cHRM", b"pHYs"},
            "PNG unapproved chunk",
        )
        require(image_header is not None or kind == b"IHDR", "PNG header order")
        require(kind == b"IDAT" or kind not in seen, "PNG duplicate chunk")
        if kind == b"IHDR":
            require(length == 13, "PNG header size")
            width, height, depth, color, compression, filtering, interlace = (
                struct.unpack(">IIBBBBB", payload)
            )
            require(
                0 < width <= MAX_DIMENSION
                and 0 < height <= MAX_DIMENSION
                and width * height <= MAX_PIXELS,
                "PNG pixel budget",
            )
            require(
                depth == 8
                and color in (2, 6)
                and compression == filtering == interlace == 0,
                "PNG requires noninterlaced 8-bit RGB or RGBA",
            )
            image_header = (width, height, 3 if color == 2 else 4)
        elif kind == b"IDAT":
            require(not idat_closed, "PNG noncontiguous image data")
            compressed.extend(payload)
        elif kind == b"IEND":
            require(
                length == 0 and b"IDAT" in seen and end == len(data),
                "PNG end or trailing bytes",
            )
            ended = True
        else:
            require(b"IDAT" not in seen, "PNG metadata order")
            if kind == b"sRGB":
                require(length == 1 and payload[0] <= 3, "PNG invalid sRGB")
            elif kind == b"gAMA":
                require(
                    length == 4 and struct.unpack(">I", payload)[0] > 0,
                    "PNG invalid gamma",
                )
            elif kind == b"cHRM":
                require(
                    length == 32
                    and all(value <= 100000 for value in struct.unpack(">8I", payload)),
                    "PNG invalid chromaticities",
                )
            elif kind == b"pHYs":
                require(
                    length == 9 and payload[-1] in (0, 1),
                    "PNG invalid pixel dimensions",
                )
        if b"IDAT" in seen and kind != b"IDAT":
            idat_closed = True
        seen.add(kind)
        offset = end
    require(ended and image_header is not None, "PNG missing end")
    width, height, channels = image_header
    stride = width * channels
    expected = height * (stride + 1)
    inflater = zlib.decompressobj()
    try:
        raw = inflater.decompress(compressed, expected + 1)
    except zlib.error:
        raise AdmissionError("PNG invalid compressed data") from None
    require(
        len(raw) == expected
        and inflater.eof
        and not inflater.unused_data
        and not inflater.unconsumed_tail,
        "PNG decoded budget or compressed trailing bytes",
    )
    pixels = bytearray(height * stride)
    for y in range(height):
        start = y * (stride + 1)
        method = raw[start]
        require(method <= 4, "PNG invalid filter")
        row = bytearray(raw[start + 1 : start + stride + 1])
        previous = memoryview(pixels)[(y - 1) * stride : y * stride] if y else None
        if method:
            for x in range(stride):
                left = row[x - channels] if x >= channels else 0
                above = previous[x] if previous is not None else 0
                corner = (
                    previous[x - channels]
                    if previous is not None and x >= channels
                    else 0
                )
                if method == 1:
                    predictor = left
                elif method == 2:
                    predictor = above
                elif method == 3:
                    predictor = (left + above) // 2
                else:
                    prediction = left + above - corner
                    a, b, c = (
                        abs(prediction - left),
                        abs(prediction - above),
                        abs(prediction - corner),
                    )
                    predictor = (
                        left if a <= b and a <= c else above if b <= c else corner
                    )
                row[x] = (row[x] + predictor) & 255
        if channels == 4:
            require(
                all(row[x] == 255 for x in range(3, stride, 4)), "PNG nonopaque pixels"
            )
        pixels[y * stride : (y + 1) * stride] = row
    return Image(width, height, channels, bytes(pixels))


def chunk(kind, payload):
    return (
        struct.pack(">I", len(payload))
        + kind
        + payload
        + struct.pack(">I", zlib.crc32(payload, zlib.crc32(kind)) & 0xFFFFFFFF)
    )


def encode_png(image):
    """Canonical pixels only: no inherited names, timestamps, profiles or text."""
    stride = image.width * image.channels
    compressor = zlib.compressobj()
    compressed = bytearray()
    view = memoryview(image.pixels)
    for start in range(0, len(view), stride):
        compressed.extend(compressor.compress(b"\x00"))
        compressed.extend(compressor.compress(view[start : start + stride]))
    compressed.extend(compressor.flush())
    header = struct.pack(
        ">IIBBBBB",
        image.width,
        image.height,
        8,
        2 if image.channels == 3 else 6,
        0,
        0,
        0,
    )
    return (
        SIGNATURE
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", compressed)
        + chunk(b"IEND", b"")
    )


def rectangle(value, width, height):
    require(
        isinstance(value, list)
        and len(value) == 4
        and all(type(n) is int for n in value),
        "Rectangle requires four integers",
    )
    x, y, w, h = value
    require(
        x >= 0 and y >= 0 and w > 0 and h > 0 and x + w <= width and y + h <= height,
        "Rectangle out of bounds",
    )
    return tuple(value)


def inside(inner, outer):
    x, y, w, h = inner
    a, b, c, d = outer
    return a <= x and b <= y and x + w <= a + c and y + h <= b + d


def overlaps(first, second):
    x, y, w, h = first
    a, b, c, d = second
    return x < a + c and a < x + w and y < b + d and b < y + h


def verify_pixels(original, candidate, crop, masks, analytical_regions):
    """Prove native-pixel crop, opaque black masks, and exact remaining samples."""
    crop = rectangle(crop, original.width, original.height)
    require(
        isinstance(masks, list) and len(masks) <= MAX_REGIONS, "Mask register budget"
    )
    require(
        isinstance(analytical_regions, list)
        and 0 < len(analytical_regions) <= MAX_REGIONS,
        "Analytical region register required",
    )
    masks = [rectangle(r, original.width, original.height) for r in masks]
    regions = [
        rectangle(r, original.width, original.height) for r in analytical_regions
    ]
    require(
        all(inside(r, crop) for r in masks + regions), "Crop removes declared region"
    )
    require(
        not any(overlaps(m, r) for m in masks for r in regions),
        "Mask alters analytical region",
    )
    require(
        not any(overlaps(m, n) for i, m in enumerate(masks) for n in masks[i + 1 :]),
        "Overlapping masks",
    )
    x, y, width, height = crop
    require(
        (candidate.width, candidate.height, candidate.channels)
        == (width, height, original.channels),
        "Resize or color conversion prohibited",
    )
    channels = original.channels
    black = b"\x00\x00\x00" if channels == 3 else b"\x00\x00\x00\xff"
    source = memoryview(original.pixels)
    target = memoryview(candidate.pixels)
    for row in range(height):
        intervals = sorted(
            (mx - x, mx - x + mw) for mx, my, mw, mh in masks if my <= row + y < my + mh
        )
        cursor = 0
        source_start = ((row + y) * original.width + x) * channels
        target_start = row * width * channels
        for left, right in intervals + [(width, width)]:
            require(
                source[
                    source_start + cursor * channels : source_start + left * channels
                ]
                == target[
                    target_start + cursor * channels : target_start + left * channels
                ],
                "Pixels changed outside masks",
            )
            if right > left:
                require(
                    target[
                        target_start + left * channels : target_start + right * channels
                    ]
                    == black * (right - left),
                    "Mask must be opaque black",
                )
            cursor = right
    return crop, masks, regions


def private_bytes(root, name, limit):
    require(
        isinstance(name, str)
        and BASENAME.fullmatch(name) is not None
        and name not in (".", ".."),
        "Private input must be a simple basename",
    )
    try:
        fd = os.open(root / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            require(
                stat.S_ISREG(info.st_mode) and info.st_size <= limit,
                "Private input type or budget",
            )
            data = stream.read(limit + 1)
            require(len(data) <= limit, "Private input grew beyond budget")
            return data
    except OSError:
        raise AdmissionError("Private input unavailable") from None


def json_object(data):
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "Duplicate JSON key")
            result[key] = value
        return result

    try:
        value = json.loads(data, object_pairs_hook=unique_pairs)
    except (ValueError, UnicodeError, RecursionError):
        raise AdmissionError("Invalid private JSON") from None
    require(isinstance(value, dict), "JSON object required")
    return value


def normalized(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def check_identifiers(text, identifiers):
    folded = normalized(text)
    compact = "".join(folded.split())
    require(
        not any(
            term in folded or "".join(term.split()) in compact for term in identifiers
        ),
        "Private identifier or prefix detected",
    )


def digest(data):
    return hashlib.sha256(data).hexdigest()


def checked_png(root, name, expected_hash):
    require(
        isinstance(expected_hash, str) and HASH.fullmatch(expected_hash) is not None,
        "Expected SHA256 required",
    )
    data = private_bytes(root, name, MAX_FILE)
    require(digest(data) == expected_hash, "PNG hash mismatch")
    return decode_png(data), len(data)


def admit(private_root, selection_name, identifiers_name, output):
    """Create one new owner packet after every selected input passes; never overwrite."""
    root = Path(private_root).resolve(strict=True)
    require(root.is_dir(), "Private root must be a directory")
    destination = Path(output)
    parent = destination.parent.resolve(strict=True)
    destination = parent / destination.name
    require(
        destination.name not in ("", ".", "..")
        and not destination.is_relative_to(root),
        "Packet must be separate from private inputs",
    )
    require(
        not destination.exists() and not destination.is_symlink(),
        "Existing packets are never replaced",
    )
    selection = json_object(private_bytes(root, selection_name, MAX_TEXT))
    require(
        set(selection) == {"schema", "evidence", "owner_review", "images"}
        and selection["schema"] == "pr8-media-selection.v1"
        and selection["evidence"] == "controlled",
        "Controlled selection schema required",
    )
    review = selection["owner_review"]
    require(
        isinstance(review, dict)
        and set(review) == REVIEW
        and all(value is True for value in review.values()),
        "Explicit owner review required",
    )
    entries = selection["images"]
    require(
        isinstance(entries, list) and 0 < len(entries) <= MAX_IMAGES,
        "Image selection budget",
    )
    try:
        identifiers = [
            normalized(line)
            for line in private_bytes(root, identifiers_name, MAX_TEXT)
            .decode("utf-8")
            .splitlines()
            if line.strip()
        ]
    except UnicodeError:
        raise AdmissionError("Invalid private identifier list") from None
    require(
        0 < len(identifiers) <= 4096
        and all(3 <= len(term) <= 256 for term in identifiers),
        "Private identifier list required; bounded terms of at least three characters",
    )
    files = []
    register = []
    total_pixels = total_bytes = 0
    keys = {
        "original",
        "original_sha256",
        "candidate",
        "candidate_sha256",
        "ocr",
        "crop",
        "masks",
        "analytical_regions",
    }
    for index, entry in enumerate(entries, 1):
        require(
            isinstance(entry, dict) and set(entry) == keys,
            "Invalid image selection entry",
        )
        original, source_bytes = checked_png(
            root, entry["original"], entry["original_sha256"]
        )
        if (entry["candidate"], entry["candidate_sha256"]) == (
            entry["original"],
            entry["original_sha256"],
        ):
            candidate, candidate_bytes = original, source_bytes
        else:
            candidate, candidate_bytes = checked_png(
                root, entry["candidate"], entry["candidate_sha256"]
            )
        total_pixels += (
            original.width * original.height + candidate.width * candidate.height
        )
        total_bytes += source_bytes + candidate_bytes
        require(
            total_pixels <= MAX_PACKET_PIXELS and total_bytes <= MAX_PACKET_BYTES,
            "Packet image budget",
        )
        crop, masks, regions = verify_pixels(
            original,
            candidate,
            entry["crop"],
            entry["masks"],
            entry["analytical_regions"],
        )
        ocr = json_object(private_bytes(root, entry["ocr"], MAX_TEXT))
        require(
            set(ocr) == {"candidate_sha256", "text"}
            and ocr["candidate_sha256"] == entry["candidate_sha256"]
            and isinstance(ocr["text"], str)
            and bool(ocr["text"].strip()),
            "Candidate-bound offline OCR transcript required",
        )
        check_identifiers(ocr["text"], identifiers)
        safe = encode_png(candidate)
        require(decode_png(safe) == candidate, "Output pixel verification failed")
        total_bytes += len(safe)
        require(total_bytes <= MAX_PACKET_BYTES, "Packet output budget")
        name = f"media-{index:03d}.png"
        files.append((name, safe))
        register.append(
            {
                "file": name,
                "original_sha256": entry["original_sha256"],
                "candidate_sha256": entry["candidate_sha256"],
                "sha256": digest(safe),
                "original_dimensions": [original.width, original.height],
                "dimensions": [candidate.width, candidate.height],
                "channels": candidate.channels,
                "crop": crop,
                "masks": masks,
                "analytical_regions": regions,
                "mask_fill": "opaque_black",
                "coordinate_space": "original_native_pixels",
                "resized": False,
                "unchanged_outside_masks": True,
            }
        )
    manifest = {
        "schema": "pr8-media-admission.v1",
        "evidence": "controlled",
        "status": "pixel_and_identifier_checks_completed",
        "release_authority": False,
        "owner_attestations": sorted(REVIEW),
        "ocr": "owner_supplied_offline_candidate_bound",
        "images": register,
    }
    files.append(
        (
            "manifest.json",
            (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode(),
        )
    )
    created = False
    created_files = []
    try:
        destination.mkdir(mode=0o700)
        created = True
        for name, data in files:
            with (destination / name).open("xb") as stream:
                created_files.append(name)
                stream.write(data)
    except OSError:
        if created:
            for name in created_files:
                (destination / name).unlink(missing_ok=True)
            destination.rmdir()
        raise AdmissionError(
            "Packet destination unavailable; existing packets are never replaced"
        ) from None
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-root", required=True, type=Path)
    parser.add_argument(
        "--selection", required=True, help="Private selection JSON basename"
    )
    parser.add_argument(
        "--identifiers", required=True, help="Private identifier/prefix list basename"
    )
    parser.add_argument(
        "--output", required=True, type=Path, help="New owner-selected packet directory"
    )
    args = parser.parse_args(argv)
    try:
        admit(args.private_root, args.selection, args.identifiers, args.output)
    except (AdmissionError, OSError):
        # Even OS exception strings can contain private paths. Do not print them.
        print(
            "Media admission rejected; inspect private inputs against the documented contract.",
            file=sys.stderr,
        )
        return 1
    print(
        "Controlled media packet created; separate owner publication review still required."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
