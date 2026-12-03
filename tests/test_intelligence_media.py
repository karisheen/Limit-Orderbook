"""Controlled authored PNGs exercise admission, not real capture or privacy approval."""

import hashlib
import json
import struct
import zlib

import pytest

from tools import pr8_admit_media as media


def png(width, height, pixels, *, channels=3, metadata=(), filter_method=0):
    """Independent fixture encoder, including all five native PNG row filters."""
    stride = width * channels
    raw = bytearray()
    for y in range(height):
        raw.append(filter_method)
        row = pixels[y * stride : (y + 1) * stride]
        previous = pixels[(y - 1) * stride : y * stride] if y else bytes(stride)
        for x, value in enumerate(row):
            left = row[x - channels] if x >= channels else 0
            above = previous[x]
            corner = previous[x - channels] if x >= channels else 0
            prediction = left + above - corner
            distances = [abs(prediction - v) for v in (left, above, corner)]
            paeth = (left, above, corner)[distances.index(min(distances))]
            predictor = (0, left, above, (left + above) // 2, paeth)[filter_method]
            raw.append((value - predictor) & 255)
    header = struct.pack(
        ">IIBBBBB", width, height, 8, 2 if channels == 3 else 6, 0, 0, 0
    )
    return (
        media.SIGNATURE
        + media.chunk(b"IHDR", header)
        + b"".join(media.chunk(kind, data) for kind, data in metadata)
        + media.chunk(b"IDAT", zlib.compress(raw))
        + media.chunk(b"IEND", b"")
    )


def sha(data):
    return hashlib.sha256(data).hexdigest()


def selection(
    tmp_path, *, original=None, candidate=None, crop=None, masks=None, regions=None
):
    private = tmp_path / "private"
    private.mkdir()
    if original is None:
        original = png(4, 3, bytes(range(36)))
    if candidate is None:
        candidate = original
    (private / "original.png").write_bytes(original)
    (private / "candidate.png").write_bytes(candidate)
    (private / "identifiers.txt").write_text(
        "PrivatePerson\nsecret-prefix\n/Users/private\n"
    )
    (private / "ocr.json").write_text(
        json.dumps(
            {
                "candidate_sha256": sha(candidate),
                "text": "Controlled engineering evidence CVD 42 BTC",
            }
        )
    )
    plan = {
        "schema": "pr8-media-selection.v1",
        "evidence": "controlled",
        "owner_review": dict.fromkeys(media.REVIEW, True),
        "images": [
            {
                "original": "original.png",
                "original_sha256": sha(original),
                "candidate": "candidate.png",
                "candidate_sha256": sha(candidate),
                "ocr": "ocr.json",
                "crop": crop if crop is not None else [0, 0, 4, 3],
                "masks": masks if masks is not None else [],
                "analytical_regions": regions
                if regions is not None
                else [[1, 1, 2, 1]],
            }
        ],
    }
    (private / "selection.json").write_text(json.dumps(plan))
    return private, plan, tmp_path / "owner-packet"


def rewrite(private, plan):
    (private / "selection.json").write_text(json.dumps(plan))


def admit(private, output):
    return media.admit(private, "selection.json", "identifiers.txt", output)


def test_original_admission_keeps_exact_native_pixels_and_private_inputs_private(
    tmp_path,
):
    original = png(
        4, 3, bytes(range(36)), metadata=((b"pHYs", struct.pack(">IIB", 144, 144, 1)),)
    )
    private, _, output = selection(tmp_path, original=original)
    manifest = admit(private, output)
    assert sorted(p.name for p in output.iterdir()) == [
        "manifest.json",
        "media-001.png",
    ]
    safe = (output / "media-001.png").read_bytes()
    assert media.decode_png(safe).pixels == bytes(range(36))
    assert b"pHYs" not in safe
    assert sha(safe) == manifest["images"][0]["sha256"]
    assert manifest["images"][0]["original_dimensions"] == [4, 3]
    assert manifest["images"][0]["dimensions"] == [4, 3]
    assert manifest["images"][0]["resized"] is False
    assert manifest["release_authority"] is False
    public = (output / "manifest.json").read_text()
    for forbidden in (
        "original.png",
        "candidate.png",
        "ocr.json",
        str(private),
        "PrivatePerson",
        "secret-prefix",
    ):
        assert forbidden not in public
    assert (private / "original.png").read_bytes() == original


def test_crop_is_unscaled_native_pixel_subrectangle(tmp_path):
    pixels = bytes(range(36))
    cropped = pixels[15:21] + pixels[27:33]
    private, _, output = selection(
        tmp_path, candidate=png(2, 2, cropped), crop=[1, 1, 2, 2]
    )
    manifest = admit(private, output)
    image = media.decode_png((output / "media-001.png").read_bytes())
    assert (image.width, image.height, image.pixels) == (2, 2, cropped)
    assert manifest["images"][0]["crop"] == (1, 1, 2, 2)


def test_mask_only_removes_declared_nonanalytical_pixels(tmp_path):
    pixels = bytes(6) + bytes(range(6, 36))
    private, _, output = selection(
        tmp_path, candidate=png(4, 3, pixels), masks=[[0, 0, 2, 1]]
    )
    manifest = admit(private, output)
    assert media.decode_png((output / "media-001.png").read_bytes()).pixels == pixels
    assert manifest["images"][0]["masks"] == [(0, 0, 2, 1)]


@pytest.mark.parametrize("method", range(5))
@pytest.mark.parametrize("channels", [3, 4])
def test_all_png_filters_preserve_exact_samples(method, channels):
    pixels = bytes(
        v
        for n in range(12)
        for v in (
            (n * 23 % 256, n * 47 % 256, n * 19 % 256)
            + ((255,) if channels == 4 else ())
        )
    )
    image = media.decode_png(png(4, 3, pixels, channels=channels, filter_method=method))
    assert image.pixels == pixels
    assert media.decode_png(media.encode_png(image)) == image


@pytest.mark.parametrize(
    "kind,payload",
    [
        (b"tEXt", b"Author\0PrivatePerson"),
        (b"iTXt", b"secret"),
        (b"zTXt", b"secret"),
        (b"eXIf", b"secret"),
        (b"iCCP", b"profile"),
        (b"acTL", b"animation"),
        (b"vpAg", b"unknown"),
    ],
)
def test_unknown_or_private_metadata_rejected(kind, payload):
    with pytest.raises(media.AdmissionError, match="unapproved"):
        media.decode_png(png(1, 1, b"\x01\x02\x03", metadata=((kind, payload),)))


def test_crc_signature_trailing_bytes_and_truncation_are_rejected():
    valid = png(1, 1, b"\x01\x02\x03")
    corrupt_crc = valid[:-1] + bytes([valid[-1] ^ 1])
    for invalid in (b"not PNG", corrupt_crc, valid + b"private trailer", valid[:-3]):
        with pytest.raises(media.AdmissionError):
            media.decode_png(invalid)


def test_compressed_trailer_and_decompression_budget_rejected():
    header = media.chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    for compressed in (
        zlib.compress(b"\x00\x01\x02\x03") + b"hidden",
        zlib.compress(bytes(10000)),
    ):
        with pytest.raises(media.AdmissionError, match="budget|trailing"):
            media.decode_png(
                media.SIGNATURE
                + header
                + media.chunk(b"IDAT", compressed)
                + media.chunk(b"IEND", b"")
            )


def test_dimensions_and_alpha_are_bounded():
    header = media.chunk(b"IHDR", struct.pack(">IIBBBBB", 8192, 8192, 8, 2, 0, 0, 0))
    with pytest.raises(media.AdmissionError, match="pixel budget"):
        media.decode_png(media.SIGNATURE + header)
    with pytest.raises(media.AdmissionError, match="nonopaque"):
        media.decode_png(png(1, 1, b"\x01\x02\x03\x00", channels=4))


@pytest.mark.parametrize(
    "change", ["outside", "colored_mask", "analytical_mask", "resize", "crop_loss"]
)
def test_changed_analytical_data_masks_and_resize_are_rejected(tmp_path, change):
    candidate = bytearray(range(36))
    crop, masks, regions = [0, 0, 4, 3], [], [[1, 1, 2, 1]]
    width, height = 4, 3
    if change == "outside":
        candidate[16] = 200
    elif change == "colored_mask":
        masks = [[0, 0, 1, 1]]
        candidate[:3] = b"\xff\xff\xff"
    elif change == "analytical_mask":
        masks = [[1, 1, 1, 1]]
        candidate[15:18] = bytes(3)
    elif change == "resize":
        width, height, candidate = 2, 2, candidate[:12]
    else:
        crop, regions = [0, 0, 2, 2], [[2, 1, 2, 1]]
        width, height, candidate = 2, 2, candidate[:6] + candidate[12:18]
    private, _, output = selection(
        tmp_path,
        candidate=png(width, height, candidate),
        crop=crop,
        masks=masks,
        regions=regions,
    )
    with pytest.raises(media.AdmissionError):
        admit(private, output)
    assert not output.exists()


@pytest.mark.parametrize(
    "change",
    ["hash", "market", "review", "empty_regions", "extra_key", "traversal", "shell"],
)
def test_selection_admission_rejects_unreviewed_or_injected_inputs(tmp_path, change):
    private, plan, output = selection(tmp_path)
    entry = plan["images"][0]
    if change == "hash":
        entry["candidate_sha256"] = "0" * 64
    elif change == "market":
        plan["evidence"] = "market"
    elif change == "review":
        plan["owner_review"]["no_receipt_code"] = False
    elif change == "empty_regions":
        entry["analytical_regions"] = []
    elif change == "extra_key":
        entry["output"] = "../../escape.png"
    elif change == "traversal":
        entry["original"] = "../original.png"
    else:
        entry["original"] = "$(touch injected).png"
    rewrite(private, plan)
    with pytest.raises(media.AdmissionError):
        admit(private, output)
    assert not output.exists()
    assert not (tmp_path / "escape.png").exists()
    assert not (tmp_path / "injected").exists()


@pytest.mark.parametrize(
    "text",
    [
        "PRIVATEPERSON",
        "secret-prefix-123",
        "Private Person",
        "／Ｕｓｅｒｓ／ｐｒｉｖａｔｅ",
    ],
)
def test_offline_identifier_and_prefix_comparison_rejects_matches(tmp_path, text):
    private, plan, output = selection(tmp_path)
    (private / "ocr.json").write_text(
        json.dumps(
            {
                "candidate_sha256": plan["images"][0]["candidate_sha256"],
                "text": text,
            }
        )
    )
    with pytest.raises(media.AdmissionError, match="identifier"):
        admit(private, output)
    assert not output.exists()


def test_ocr_must_be_bound_to_selected_candidate(tmp_path):
    private, _, output = selection(tmp_path)
    (private / "ocr.json").write_text(
        json.dumps({"candidate_sha256": "0" * 64, "text": "safe"})
    )
    with pytest.raises(media.AdmissionError, match="Candidate-bound"):
        admit(private, output)
    assert not output.exists()


def test_input_symlink_and_existing_output_rejected(tmp_path):
    private, _, output = selection(tmp_path)
    original = (private / "original.png").read_bytes()
    (private / "original.png").unlink()
    (tmp_path / "external.png").write_bytes(original)
    (private / "original.png").symlink_to(tmp_path / "external.png")
    with pytest.raises(media.AdmissionError):
        admit(private, output)
    (private / "original.png").unlink()
    (private / "original.png").write_bytes(original)
    output.mkdir()
    (output / "keep").write_text("owner content")
    with pytest.raises(media.AdmissionError):
        admit(private, output)
    assert (output / "keep").read_text() == "owner content"


def test_all_selected_candidates_validate_before_any_public_output(tmp_path):
    private, plan, output = selection(tmp_path)
    second = dict(plan["images"][0], candidate_sha256="0" * 64)
    plan["images"].append(second)
    rewrite(private, plan)
    with pytest.raises(media.AdmissionError):
        admit(private, output)
    assert not output.exists()


def test_duplicate_json_keys_and_error_output_do_not_disclose_private_data(
    tmp_path, capsys
):
    with pytest.raises(media.AdmissionError):
        media.json_object(b'{"schema":1,"schema":2}')
    private, plan, output = selection(tmp_path)
    plan["images"][0]["candidate"] = "PrivatePerson.png"
    rewrite(private, plan)
    assert (
        media.main(
            [
                "--private-root",
                str(private),
                "--selection",
                "selection.json",
                "--identifiers",
                "identifiers.txt",
                "--output",
                str(output),
            ]
        )
        == 1
    )
    captured = capsys.readouterr()
    assert "rejected" in captured.err
    assert "PrivatePerson" not in captured.err
    assert str(private) not in captured.err


def test_crop_and_mask_coordinates_are_in_original_native_pixels(tmp_path):
    pixels = bytes(range(36))
    cropped = bytes(3) + pixels[18:21] + pixels[27:33]
    private, _, output = selection(
        tmp_path,
        candidate=png(2, 2, cropped),
        crop=[1, 1, 2, 2],
        masks=[[1, 1, 1, 1]],
        regions=[[2, 1, 1, 2]],
    )
    admit(private, output)
    assert media.decode_png((output / "media-001.png").read_bytes()).pixels == cropped


def test_packet_pixel_budget_and_private_output_location_rejected(
    tmp_path, monkeypatch
):
    private, _, output = selection(tmp_path)
    with pytest.raises(media.AdmissionError, match="separate"):
        admit(private, private / "packet")
    monkeypatch.setattr(media, "MAX_PACKET_PIXELS", 23)
    with pytest.raises(media.AdmissionError, match="Packet image budget"):
        admit(private, output)
    assert not output.exists()
