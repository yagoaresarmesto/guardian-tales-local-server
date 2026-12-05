# SPDX-License-Identifier: Apache-2.0
"""Use the always-loaded common font in the two Clash information popups."""

import hashlib
import json
import zlib
from datetime import datetime, timezone
from io import BytesIO
from zipfile import ZipFile

BUNDLE = "AssetBundles/Android/ondemand/guild_war/ui"
ARCHIVE = "AssetBundles/Android/ondemand/guild_war.zip"
INDEX = "Android.index"
OVERLAY = "clash-fonts"
MEMBER = "guild_war/ui"
PREFABS = (
    "assets/ui s3/prefabs/guildwar/guildwarcastleinfopopup.prefab",
    "assets/ui s3/prefabs/guildwar/guildwarrewardinfopopup.prefab",
)
KOREAN_FONT = -2169308899301120469
KOREAN_FILE = "CAB-68139ae16c7c03b12f8afb2398d88b45"
COMMON_FONT = 7368397177819571587
COMMON_FILE = "CAB-164ecad3cde4639a3f9388d750378f74"


def patch_bundle(source):
    import UnityPy

    env = UnityPy.load(source)
    if not all(name in env.container for name in PREFABS):
        return None
    patched = 0
    for name in PREFABS:
        prefab = env.container[name]
        dependencies = [entry.path for entry in prefab.assetsfile.externals]
        if not any(COMMON_FILE in path for path in dependencies):
            return None
        common = next(i for i, path in enumerate(dependencies, 1) if COMMON_FILE in path)
        objects = [prefab.read()]
        while objects:
            for entry in objects.pop().m_Component:
                ref = entry.component
                if ref.type.name in {"Transform", "RectTransform"}:
                    objects.extend(
                        child.read().m_GameObject.read() for child in ref.read().m_Children
                    )
                elif (
                    ref.type.name == "MonoBehaviour"
                    and ref.read().m_Script.read().m_ClassName == "UILabel"
                ):
                    label = ref.read_typetree()
                    font = label.get("mTrueTypeFont") or {}
                    file_id = font.get("m_FileID", 0)
                    if (
                        font.get("m_PathID") == KOREAN_FONT
                        and 0 < file_id <= len(dependencies)
                        and KOREAN_FILE in dependencies[file_id - 1]
                    ):
                        label["mTrueTypeFont"] = {"m_FileID": common, "m_PathID": COMMON_FONT}
                        ref.deref().save_typetree(label)
                        patched += 1
    return env.file.save(packer="lz4") if patched else None


def patch_archive(path, bundle):
    with ZipFile(path) as original:
        if MEMBER not in original.namelist():
            raise ValueError("Clash artwork archive is missing its UI bundle")
        result = BytesIO()
        with ZipFile(result, "w") as archive:
            for entry in original.infolist():
                archive.writestr(
                    entry, bundle if entry.filename == MEMBER else original.read(entry)
                )
        return result.getvalue()


def build(source_root, directory, source_index, key):
    """Prepare a bundle, its on-demand ZIP and the matching encrypted index."""
    from guardian_tales.administration.andras_trial_labels import cipher, decode_resource

    raw = source_index.read_bytes()
    plain = decode_resource(raw, key).decode()
    source = (source_root / BUNDLE).read_bytes()
    patched = patch_bundle(source)
    if not patched:
        raise ValueError("No matching Clash popup font bindings were found")
    lines = plain.splitlines()
    (at,) = [i for i, line in enumerate(lines) if line.split("\t", 1)[0] == BUNDLE]
    path, checksum, size, _ = lines[at].split("\t")
    if checksum != hashlib.sha1(source).hexdigest() or int(size) != len(source):
        raise ValueError("Clash UI bundle differs from its source index")
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines[at] = "\t".join((path, hashlib.sha1(patched).hexdigest(), str(len(patched)), stamp))
    decoded = ("\n".join(lines) + "\n").encode()
    compressor = zlib.compressobj(level=9, wbits=-15)
    compressed = compressor.compress(decoded) + compressor.flush()
    padding = 16 - len(compressed) % 16
    iv = raw[:16]
    encryptor = cipher(key, iv).encryptor()
    sealed = iv + encryptor.update(compressed + bytes([padding]) * padding) + encryptor.finalize()
    if decode_resource(sealed, key) != decoded:
        raise ValueError("Clash client index did not round-trip")
    manifest = {"source_index": hashlib.sha256(raw).hexdigest(), "files": {}}
    for relative, content in (
        (BUNDLE, patched),
        (ARCHIVE, patch_archive(source_root / ARCHIVE, patched)),
        (INDEX, sealed),
    ):
        dest = directory / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        manifest["files"][relative] = hashlib.sha256(content).hexdigest()
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def installed(directory, index_checksum):
    manifest = directory / "manifest.json"
    if not manifest.is_file():
        return {}
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if data["source_index"] != index_checksum or data["files"].keys() != {INDEX, BUNDLE, ARCHIVE}:
        return {}
    files = {}
    for relative, checksum in data["files"].items():
        path = (directory / relative).resolve()
        if not path.is_relative_to(directory.resolve()) or not path.is_file():
            return {}
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != checksum:
                return {}
        files[relative] = (path, checksum)
    return files
