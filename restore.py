"""Restore the project indexed by the adjacent parts.json. Python 3.12+, no packages."""

import argparse
import concurrent.futures
import hashlib
import http.client
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile


SUMS = "SHA256SUMS.txt"
BLOCK = 1024 * 1024
HEX = re.compile(r"[A-Fa-f0-9]{64}")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def component(name):
    if (not isinstance(name, str) or not name or name.endswith((" ", "."))
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            or PureWindowsPath(name).is_reserved()):
        raise ValueError(f"unsafe path component {name!r}")
    return name


def relative(name):
    return "/".join(component(part) for part in name.split("/"))


def regular(path):
    if path.is_symlink() or path.is_junction() or not path.is_file():
        raise ValueError(f"not a regular file: {path}")


def directory(path):
    if path.is_symlink() or path.is_junction():
        raise ValueError(f"refusing link: {path}")
    path.mkdir(exist_ok=True)
    return path


def read_index(path):
    data = json.loads(path.read_text("utf-8-sig"))
    project, url, parts = component(data["project"]), data["url"], data["parts"]
    if not re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+/releases/download/[\w.+-]+/", url):
        raise ValueError("expected a GitHub Release download URL ending in /")
    if not isinstance(parts, list) or not parts:
        raise ValueError("empty parts list")
    names = set()
    for part in parts:
        name = component(part["name"])
        if (not name.lower().endswith(".zip") or name.casefold() in names
                or type(part["bytes"]) is not int or part["bytes"] <= 0
                or not HEX.fullmatch(part["sha256"])):
            raise ValueError(f"bad or duplicate part: {name}")
        names.add(name.casefold())
        part["sha256"] = part["sha256"].lower()
    return project, url, parts


class GitHubRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urlsplit(newurl)
        host = target.hostname or ""
        if (target.scheme != "https" or target.username is not None
                or target.port not in (None, 443)
                or not (host == "github.com" or host.endswith(".githubusercontent.com"))):
            raise ValueError("unexpected download redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, part, target):
    """Only the private .partial file may be restarted. Never replace a verified ZIP."""
    partial = target.with_suffix(".zip.partial")
    total = part["bytes"]
    opener = urllib.request.build_opener(GitHubRedirects())
    for attempt in range(5):
        if partial.is_symlink() or partial.is_junction():
            raise ValueError(f"unsafe cache entry: {partial.name}")
        start = 0
        if partial.exists():
            regular(partial)
            if partial.stat().st_nlink != 1:
                raise ValueError(f"unexpected hard link: {partial.name}")
            start = partial.stat().st_size
            if start >= total:
                if start == total and digest(partial) == part["sha256"]:
                    break
                partial.unlink()
                start = 0
        headers = {"User-Agent": "BlenderProjectRestore/1.0", "Accept-Encoding": "identity"}
        if start:
            headers["Range"] = f"bytes={start}-"
        retry_after = 0
        try:
            req = urllib.request.Request(url + urllib.parse.quote(target.name), headers=headers)
            with opener.open(req, timeout=90) as response:
                if response.status == 206:
                    expected = f"bytes {start}-{total - 1}/{total}"
                    if response.headers.get("Content-Range") != expected:
                        raise OSError("wrong resume range")
                elif response.status == 200:
                    start = 0
                else:
                    raise OSError(f"HTTP {response.status}")
                with partial.open("ab" if start else "wb") as stream:
                    while chunk := response.read(BLOCK):
                        if stream.tell() + len(chunk) > total:
                            raise OSError("overlong response")
                        stream.write(chunk)
            if partial.stat().st_size != total or digest(partial) != part["sha256"]:
                raise OSError("incomplete download or SHA-256 mismatch")
            break
        except (OSError, http.client.HTTPException) as error:
            if isinstance(error, urllib.error.HTTPError):
                wait = error.headers.get("Retry-After", "")
                retry_after = min(300, int(wait)) if wait.isdigit() else 0
                error.close()
                if error.code in {401, 404, 410}:
                    raise ValueError(f"{target.name}: HTTP {error.code}") from None
            if attempt == 4:
                raise ValueError(f"{target.name}: download failed after 5 attempts ({error})") from None
            time.sleep(max(retry_after, 2 ** (attempt + 1)))
    # Publish with exclusive creation, even on systems without hard links.
    try:
        os.link(partial, target)
    except FileExistsError:
        raise
    except OSError:
        with target.open("xb") as dest, partial.open("rb") as src:
            shutil.copyfileobj(src, dest, BLOCK)
        if digest(target) != part["sha256"]:
            raise ValueError(f"cache write failed: {target.name}")
    partial.unlink()


def obtain(folder, url, part, offline):
    path = folder / part["name"]
    if path.is_symlink() or path.is_junction():
        raise ValueError(f"refusing link: {path}")
    if path.exists() or offline:
        regular(path)
        if path.stat().st_size != part["bytes"] or digest(path) != part["sha256"]:
            raise ValueError(f"part size or SHA-256 mismatch: {path.name}")
        return False
    download(url, part, path)
    return True


def read_sums(raw):
    sums = {}
    for line in raw.decode("utf-8-sig").splitlines():
        checksum, sep, rel = line.partition("  ")
        if not sep or not HEX.fullmatch(checksum):
            raise ValueError(f"malformed {SUMS} entry")
        path = relative(rel)
        if path in sums or path.casefold() == SUMS.casefold():
            raise ValueError(f"duplicate or recursive checksum: {path}")
        sums[path] = checksum.lower()
    if not sums:
        raise ValueError(f"empty {SUMS}")
    sums[SUMS] = hashlib.sha256(raw).hexdigest()
    return sums


def same_set(expected, actual):
    extra, missing = actual - expected, expected - actual
    if extra:
        raise ValueError(f"unexpected file: {min(extra)}")
    if missing:
        raise ValueError(f"missing file: {min(missing)}")


def inventory(project, archives):
    files = {}
    aliases = set()
    sums = None
    for path in archives:
        with zipfile.ZipFile(path) as archive:
            for member in archive.infolist():
                original = member.orig_filename
                if original != member.filename or member.flag_bits & 1:
                    raise ValueError(f"invalid ZIP entry in {path.name}")
                kind = stat.S_IFMT(member.external_attr >> 16)
                if kind not in (0, stat.S_IFREG, stat.S_IFDIR):
                    raise ValueError(f"non-regular ZIP entry: {original}")
                entry = relative(original.removesuffix("/"))
                top, _, rel = entry.partition("/")
                if top != project:
                    raise ValueError(f"outside project: {entry}")
                if member.is_dir():
                    continue
                if not rel or kind == stat.S_IFDIR or rel.casefold() in aliases:
                    raise ValueError(f"duplicate or invalid file: {entry}")
                aliases.add(rel.casefold())
                files[rel] = (path, original)
                if rel == SUMS:
                    if member.file_size > 16 * BLOCK:
                        raise ValueError("oversized checksum list")
                    sums = read_sums(archive.read(member))
    if sums is None:
        raise ValueError(f"missing {SUMS}")
    same_set(set(sums), set(files))
    for rel in files:
        if any(parent.as_posix().casefold() in aliases for parent in Path(rel).parents):
            raise ValueError(f"file also used as directory: {rel}")
    return files, sums


def present(root, sums):
    found = set()
    for folder, subdirs, names in root.walk(on_error=raise_error):
        for name in subdirs:
            path = folder / name
            if path.is_symlink() or path.is_junction():
                raise ValueError(f"refusing link: {path}")
        for name in names:
            path = folder / name
            regular(path)
            rel = path.relative_to(root).as_posix()
            if rel not in sums:
                raise ValueError(f"unexpected file: {rel}")
            if digest(path) != sums[rel]:
                raise ValueError(f"different contents, no overwrite: {rel}")
            found.add(rel)
    return found


def raise_error(error):
    raise error


def extract(root, files, sums):
    existing = present(root, sums)
    groups = {}
    for rel, (path, entry) in files.items():
        if rel not in existing:
            groups.setdefault(path, []).append((rel, entry))
    for path, group in groups.items():
        with zipfile.ZipFile(path) as archive:
            for rel, entry in group:
                dest = root
                for folder in rel.split("/")[:-1]:
                    dest = directory(dest / folder)
                dest = root / rel
                # Keep an interrupted extraction outside the verified project tree.
                with tempfile.TemporaryDirectory(dir=root.parent, prefix=".extract-") as tmp:
                    staged = Path(tmp) / "file"
                    with archive.open(entry) as src, staged.open("xb") as output:
                        shutil.copyfileobj(src, output, BLOCK)
                    if digest(staged) != sums[rel]:
                        raise ValueError(f"file SHA-256 mismatch: {rel}")
                    try:
                        os.link(staged, dest)
                    except FileExistsError:
                        raise
                    except OSError:
                        with dest.open("xb") as output, staged.open("rb") as src:
                            shutil.copyfileobj(src, output, BLOCK)
    same_set(set(sums), present(root, sums))
    return len(existing)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="parent of the restored project")
    parser.add_argument("--offline", type=Path, help="use only ZIP files in this directory")
    parser.add_argument("--jobs", type=int, default=4, help="parallel downloads, 1 to 16")
    args = parser.parse_args()
    if not 1 <= args.jobs <= 16:
        parser.error("--jobs must be from 1 to 16")
    project, url, parts = read_index(Path(__file__).resolve().with_name("parts.json"))
    args.destination.mkdir(parents=True, exist_ok=True)
    parent = args.destination.resolve()
    root = directory(parent / project)
    folder = args.offline
    if folder is None:
        folder = directory(parent / (".volumes-" + project))
    offline = args.offline is not None
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        results = pool.map(lambda part: obtain(folder, url, part, offline), parts)
        fetched = sum(results)
    print(f"PASS {project} ZIP SHA-256 count={len(parts)} bytes={sum(p['bytes'] for p in parts)}"
          f" downloaded={fetched} reused={len(parts) - fetched}", flush=True)
    files, sums = inventory(project, [folder / part["name"] for part in parts])
    reused = extract(root, files, sums)
    print(f"PASS {project} files={len(files)} indexed={len(sums) - 1} reused={reused}"
          " missing=0 extra=0 mismatched=0")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, TypeError, KeyError, zipfile.BadZipFile, RuntimeError) as err:
        sys.exit(f"ERROR: {err}")
