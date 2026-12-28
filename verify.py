"""Read-only package checks. Python 3.12 and FFmpeg with framecrc support.

    python verify.py ./delivery/Meridian [--ffmpeg /path/to/ffmpeg]

The project directory must be the unpacked project, not the Git repository.
Use the companion reopen.py in Blender to test the actual source scenes.
"""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import platform
import re
import struct
import subprocess
import sys
import wave
import zlib

SHOTS = ("SH01", "SH02", "SH03")
SUMS = "SHA256SUMS.txt"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as src:
        return list(csv.DictReader(src))


def check_png(data, name):
    require(data.startswith(b"\x89PNG\r\n\x1a\n"), f"{name}: PNG signature")
    expected = struct.pack(">II5B", 1920, 1080, 16, 2, 0, 0, 0)
    view = memoryview(data)
    pos, payload = 8, 0
    while pos + 12 <= len(data):
        length, tag = struct.unpack_from(">I4s", data, pos)
        end = pos + length + 12
        require(end <= len(data), f"{name}: truncated PNG")
        require(zlib.crc32(view[pos+4:end-4]) == struct.unpack_from(">I", data, end-4)[0],
                f"{name}: CRC mismatch at byte {pos}")
        if pos == 8:
            require(tag == b"IHDR" and data[pos+8:end-4] == expected, f"{name}: IHDR")
        if tag == b"IDAT":
            payload += length
        if tag == b"IEND":
            require(length == 0 and end == len(data) and payload > 0, f"{name}: PNG end")
            return
        pos = end
    raise ValueError(f"{name}: no IEND")


def inventory(root):
    sums, files = {}, {}
    require((root / SUMS).is_file() and not (root / SUMS).is_symlink(), f"Invalid {SUMS}")
    for n, line in enumerate((root / SUMS).read_text(encoding="utf-8-sig").splitlines(), 1):
        match = re.fullmatch(r"([0-9a-fA-F]{64})  (.+)", line)
        require(match, f"{SUMS}: malformed line {n}")
        digest, name = match.groups()
        require(name not in sums and name != SUMS, f"{SUMS}: duplicate or self entry {name}")
        sums[name] = digest.lower()
    for path in root.rglob("*"):
        name = path.relative_to(root).as_posix()
        require(not path.is_symlink() and not path.is_junction(), f"Linked path {name}")
        if not path.is_dir() and name != SUMS:
            require(path.is_file() and path.stat().st_size > 0, f"Invalid file {name}")
            files[name] = path
    diff = set(files) ^ set(sums)
    require(not diff, f"Missing/unlisted paths: {sorted(diff)[:5]}")
    frames = {f"04_render/{shot}/{f:04d}.png" for shot in SHOTS for f in range(1, 241)}
    require({n for n in files if n.startswith("04_render/")} == frames, "Frame sequence paths")
    for name, path in sorted(files.items()):
        if name in frames:
            data = path.read_bytes()
            check_png(data, name)
            digest = hashlib.sha256(data).hexdigest()
        else:
            with path.open("rb") as src:
                digest = hashlib.file_digest(src, "sha256").hexdigest()
        require(digest == sums[name], f"SHA-256 mismatch for {name}")
    print(f"PASS SHA-256 {len(sums)} files excluding {SUMS}, exact path set")
    print(f"PASS {len(frames)} PNG 1920x1080 RGB16, SH01-SH03 0001-0240, chunk CRCs")
    return sums


def projects(root, sums):
    m = read_json(root / "manifest.json")
    require(re.fullmatch(r"[A-Za-z0-9_-]+", m["project"]), "Invalid project name")
    for key, value in {"total_frames": 720, "seconds": 30, "fps": 24,
                       "resolution": [1920, 1080]}.items():
        require(m[key] == value, f"manifest.json: {key}")
    records = {entry["path"]: entry for entry in m["files"]}
    require(len(records) == len(m["files"]) and set(records) == set(sums) - {"manifest.json"},
            "manifest.json file set")
    for name, entry in records.items():
        require(entry["bytes"] == (root / name).stat().st_size and entry["sha256"] == sums[name],
                f"manifest.json: {name}")
    blends = {f"01_project/{shot}.blend" for shot in SHOTS} | {"05_edit/Master.blend"}
    require({n for n in sums if re.search(r"\.blend\d*$", n, re.I)} == blends, "Blend set")
    for name in blends:
        with (root / name).open("rb") as src:
            require(re.fullmatch(rb"BLENDER[-_][vV]405", src.read(12)), f"{name}: Blender 4.5 header")
    rows = read_csv(root / "shotlist.csv")
    require(len(rows) == len(m["shots"]) == 3, "Shot count")
    for j, (shot, row, spec) in enumerate(zip(SHOTS, rows, m["shots"])):
        require(row["shot"] == spec["shot"] == shot, f"Shot name {shot}")
        for key, value in {"start_frame": j*240+1, "end_frame": (j+1)*240, "local_in": 1,
                           "local_out": 240, "seconds": 10}.items():
            require(int(row[key]) == int(spec[key]) == value, f"{shot}: {key}")
        for key, value in {"project": f"01_project/{shot}.blend", "preview": f"08_preview/{shot}.mp4",
                           "contact": f"08_preview/{shot}.jpg"}.items():
            require(row[key] == spec[key] == value and value in sums, f"{shot}: {key}")
        require(row["sequence"] == spec["sequence"] == f"04_render/{shot}/", f"{shot}: sequence")
        for key, f in (("start_tc", j*240), ("end_tc", (j+1)*240-1)):
            require(row[key] == spec[key] == f"00:00:{f//24:02d}:{f%24:02d}", f"{shot}: {key}")
    print("PASS manifest, shot list, 3 Blender 4.5 scene headers + 1 edit header")
    return m


def check_audio(path):
    with wave.open(str(path), "rb") as wav:
        require(wav.getparams()[:5] == (2, 2, 48000, 1440000, "NONE"), "WAV properties")
        data = wav.readframes(wav.getnframes())
        require(len(data) == 5760000 and any(data), "WAV silence or truncation")
    print("PASS Foley.wav PCM16 stereo 48000 Hz, 1440000 samples/channel")


def movie(ff, path, width, frames):
    """Decode every frame and sample. Never infer frame count from container duration."""
    run = subprocess.run([ff, "-nostdin", "-hide_banner", "-xerror", "-threads", "2",
                          "-i", str(path), "-map", "0:v:0", "-map", "0:a:0",
                          "-threads", "2", "-fps_mode", "passthrough", "-f", "framecrc", "-"],
                         capture_output=True, encoding="utf-8", errors="replace")
    require(run.returncode == 0, f"{path.name}: {run.stderr[-450:]}")
    meta = run.stderr.partition("Stream mapping:")[0]
    res, seconds = f"{width}x{width*9//16}", frames // 24
    require(re.search(r"Video: h264\b.*\b" + res + r"\b.*\b24 fps\b", meta)
            and re.search(r"Audio: aac\b.*48000 Hz, stereo", meta)
            and f"Duration: 00:00:{seconds:02d}.00," in meta, f"{path.name}: stream metadata")
    require("#tb 0: 1/24\n" in run.stdout and "#tb 1: 1/48000\n" in run.stdout,
            f"{path.name}: unexpected time base")
    count, samples = 0, 0
    for line in run.stdout.splitlines():
        if not line or line.startswith("#"):
            continue
        stream, _, pts, duration, size = map(int, line.split(",")[:5])
        if stream == 0:
            require(pts == count and duration == 1 and size > 0, f"{path.name}: frame {count}")
            count += 1
        else:
            require(stream == 1 and pts == samples and duration > 0 and size == 4 * duration,
                    f"{path.name}: audio discontinuity at {samples}")
            samples += duration
    # Some FFmpeg builds retain a fraction of the final 1024-sample AAC packet.
    require(count == frames and 0 <= samples - 48000*seconds < 1024,
            f"{path.name}: decoded {count} frames, {samples} samples/channel")
    return count


def videos(ff, root, project):
    preview = root / "08_preview"
    master = root / "07_output" / f"{project}_v1.0.mp4"
    count = movie(ff, master, 1920, 720)
    print(f"PASS {master.name} 1920x1080 H.264 24fps {count} frames 30s AAC stereo 48000 Hz")
    clips = [(f"{shot}.mp4", 960, 240) for shot in SHOTS]
    clips += [("Trial_v0.1.mp4", 1280, 240), ("Review_v0.9.mp4", 1280, 720)]
    decoded = sum(movie(ff, preview / filename, width, frames) for filename, width, frames in clips)
    print(f"PASS 3 shot previews + 10s trial + 30s review, {decoded} frames decoded with audio")


def motion(path, order_id):
    m = read_json(path)
    tr = m["track"]
    require(m["id"] == order_id and m["frames"] == len(tr) == 720, "Motion ID/frame count")
    watch = order_id == 5467
    for i, row in enumerate(tr, 1):
        require(len(row) == (8 if watch else 5) and row[0] == i and all(map(math.isfinite, row)),
                f"Motion row {i}")
        if watch:
            require(all(a + 1e-5 >= b for a, b in zip(row[2:-1], row[3:]))
                    and (row[-1] <= .001 or row[1] > 1), f"Assembly order at {i}")
        elif i < 149 or i > 563:
            require(max(map(abs, row[1:])) < 1e-5, f"Off-grip movement at {i}")
    if watch:
        err = m["restored_max_component"]
        require(0 <= err * math.sqrt(3) * 10 < .1 and tr[0][1:] == tr[-1][1:]
                and all(max(row[k] for row in tr) > 0 for k in range(1, 8)), "Assembly reset")
        print(f"PASS Motion.json 720 rows, 7 axes, restored matrix max component error {err:g}")
    else:
        jumps = m["switch_jumps"]
        require(set(jumps) == {"149", "564"} and all(0 <= v < 1e-5 for v in jumps.values())
                and m["overlaps"] == {} and m["sampled_poses"] > 0 and 0 <= m["hold_max_component"] < 1e-5
                and max(row[3] for row in tr) > 0 and max(abs(row[4]) for row in tr) < 1e-5, "Grip report")
        print(f"PASS Motion.json 720 rows, max switch jump {max(jumps.values()):g}, "
              f"0 overlaps reported in {m['sampled_poses']} tested poses")


def evidence(root):
    qc = root / "08_preview" / "Checks"
    rows = read_csv(qc / "Reproduction.csv")
    require(len(rows) == 9, "Reproduction row count")
    errors = []
    for j, row in enumerate(rows):
        shot, frame = SHOTS[j // 3], (1, 120, 240)[j % 3]
        g = (j // 3) * 240 + frame
        sec, sub = divmod(g - 1, 24)
        require(row["shot"] == shot and int(row["frame"]) == frame and int(row["master_frame"]) == g
                and row["timecode"] == f"00:00:{sec:02d}:{sub:02d}"
                and (qc / f"{shot}_{frame:04d}.jpg").is_file(), f"Reproduction {shot}/{frame}")
        a, b = float(row["rerender_MAE_8bit_480w"]), float(row["mp4_MAE_8bit_480w"])
        require(0 <= a < 2 and 0 <= b < 5, f"Reproduction MAE {shot}/{frame}")
        errors.append((a, b))
    cont = read_json(qc / "Continuity.json")
    require(cont["frame_count"] == len(cont["mean_RGB"]) == 720
            and all(3 < v < 248 for v in cont["mean_RGB"]), "Continuity record")
    require((qc / "Edit_test.jpg").is_file() and (qc.parent / "Contact.jpg").is_file(), "Contact sheets")
    print(f"PASS 9 timecodes + comparisons, reported max MAE at 480w "
          f"render {max(a for a, b in errors):g}, MP4 {max(b for a, b in errors):g}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--ffmpeg", default="ffmpeg", help="FFmpeg executable (version 6 or newer)")
    args = parser.parse_args()
    root = args.project.resolve(strict=True)
    version = subprocess.check_output([args.ffmpeg, "-version"], encoding="utf-8", errors="replace")
    print(f"{platform.system()} {platform.release()} {platform.machine()} "
          f"Python {platform.python_version()} FFmpeg {version.split()[2]}")
    m = projects(root, inventory(root))
    check_audio(root / "06_audio" / "Foley.wav")
    videos(args.ffmpeg, root, m["project"])
    motion(root / "08_preview" / "Checks" / "Motion.json", m["order_id"])
    evidence(root)
    print(f"PASS {m['project']} #{m['order_id']} package checks")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, IndexError, KeyError, TypeError, EOFError, wave.Error,
            subprocess.SubprocessError, struct.error, csv.Error) as error:
        sys.exit(f"FAIL {error}")
