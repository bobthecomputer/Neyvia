"""Make the three files of a Windows release: the installer, its signature, and the list installed apps read (latest.json).

    python scripts/publish_desktop_update.py --check-key    is this the key that installed apps trust? (seconds)
    python scripts/publish_desktop_update.py                build, sign and check, on the PC that holds the key
    python scripts/publish_desktop_update.py --build        only build the installer; needs no key
    python scripts/publish_desktop_update.py --sign         only sign the installer that is already built
    python scripts/publish_desktop_update.py --no-build     check the signed installer and write the list

.github/workflows/publish-desktop-release.yml runs the last three, each in a step of its own, and puts the files in a draft
release. By hand the first two run on the PC that holds the key (scripts/desktop_update_key.py), and the files go into a
GitHub release tagged neyvia-v<version>. Nothing is uploaded from here. The version is set with scripts/set_version.py.

A build runs code of hundreds of packages, so it never gets the key: only Tauri's own signing tool does, after the build.

Installed apps refuse an update signed with any other key and only write that to their log, so a wrong key looks like a
good release that nobody receives. That is why the signature is checked here, against the key built into the app.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import desktop_update_key  # noqa: E402
import set_version  # noqa: E402

KEY, PASSWORD = "TAURI_SIGNING_PRIVATE_KEY", "TAURI_SIGNING_PRIVATE_KEY_PASSWORD"


def signing_env() -> dict[str, str]:
    """This process's environment with the key in it: from the two GitHub secrets, or this PC's protected copy."""
    key = os.environ.get(KEY, "").strip()  # pasted into GitHub's page it often ends in a line break, which the tool refuses
    if key:
        return {**os.environ, KEY: key, PASSWORD: os.environ.get(PASSWORD, "")}
    if os.name == "nt" and desktop_update_key.KEY_FILE.is_file():
        return {**os.environ, KEY: desktop_update_key.private_key(), PASSWORD: desktop_update_key.password()}
    raise SystemExit(f"There is no update key here. On GitHub, set the secrets {KEY} and {PASSWORD}; "
                     "on the PC that publishes, bring it back with scripts/desktop_update_key.py.")


def _node() -> str:
    node = shutil.which("node")
    if not node:
        raise SystemExit("The desktop build tools are missing. Install Node.js and run: npm ci")
    return node


def _tauri(tree: Path, env: dict[str, str], *args: str, quiet: bool = False) -> int:
    program = tree / "node_modules" / "@tauri-apps" / "cli" / "tauri.js"
    if not program.is_file():
        raise SystemExit("The desktop build tools are missing. Run: npm ci")
    return subprocess.run([_node(), str(program), *args], cwd=tree, env=env, check=False, capture_output=quiet).returncode


def _hidden_paths(tree: Path) -> str:
    """The compiler flags that keep this PC's folders, and with them its account name, out of the program."""
    helper = (tree / "scripts" / "stage_evolver_core.mjs").as_uri()
    done = subprocess.run([_node(), "--input-type=module", "-e", f"import {{ buildPathsRemapped }} from {json.dumps(helper)};"
                           "process.stdout.write(buildPathsRemapped(process.cwd()).CARGO_ENCODED_RUSTFLAGS)"],
                          cwd=tree, capture_output=True, text=True, encoding="utf-8", check=False)
    if done.returncode != 0:
        raise SystemExit("The build settings that hide this PC's folders could not be read:\n" + done.stderr[-1000:])
    return done.stdout


def _second_line(encoded: str) -> bytes:
    """The bytes in a minisign key or signature: two letters, eight bytes of key number, then the key or signature."""
    try:
        return base64.b64decode(base64.b64decode(encoded).decode("utf-8").splitlines()[1])
    except (binascii.Error, UnicodeDecodeError, IndexError):
        return b""


def _signed_name(signature: str) -> tuple[str, bytes, bytes]:
    """The file name a signature was made for, the signed note it stands in, and the signature over that note."""
    try:
        note, seal = base64.b64decode(signature).decode("utf-8").splitlines()[2:4]
        said = note.removeprefix("trusted comment: ")
        name = next((part.removeprefix("file:") for part in said.split("\t") if part.startswith("file:")), "")
        return name, said.encode("utf-8"), base64.b64decode(seal)
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return "", b"", b""


def signature_problem(file: Path, signature: str, public_key: str) -> str:
    """Why an installed app would refuse this file, or "" when it would take it."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    trusted, signed = _second_line(public_key), _second_line(signature)
    if len(trusted) != 42 or len(signed) != 74 or signed[:2] != b"ED":
        return "The signature or the app's key cannot be read."
    if signed[2:10] != trusted[2:10]:
        return (f"It is signed with key {signed[2:10][::-1].hex().upper()}, but installed apps trust only "
                f"{trusted[2:10][::-1].hex().upper()} and would refuse this update.")
    with file.open("rb") as stream:
        digest = hashlib.file_digest(stream, hashlib.blake2b).digest()
    try:
        Ed25519PublicKey.from_public_bytes(trusted[10:]).verify(signed[10:], digest)
    except InvalidSignature:
        return "The signature does not belong to this file."
    # Apps compare the signed name with the version the list offers, so an old installer cannot pass for a new one.
    name, note, seal = _signed_name(signature)
    try:
        Ed25519PublicKey.from_public_bytes(trusted[10:]).verify(seal, signed[10:] + note)
    except InvalidSignature:
        return "The file name in the signature was changed after signing."
    if name != file.name:
        return f"It was signed as {name or 'a file without a name'}, and installed apps take only {file.name} for this version."
    return ""


def _config(tree: Path) -> dict:
    return json.loads((tree / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))


def check_key(tree: Path) -> str:
    """Sign a few bytes with the key and ask whether an installed app would accept them."""
    with tempfile.TemporaryDirectory(prefix="neyvia-key-") as folder:
        sample = Path(folder) / "sample.txt"
        sample.write_text("Neyvia\n", encoding="utf-8")
        signature = Path(f"{sample}.sig")
        # The tool's own output stays out of the log: it is about the key.
        if _tauri(tree, signing_env(), "signer", "sign", str(sample), quiet=True) != 0 or not signature.is_file():
            return f"The key could not sign: {KEY} is not a Tauri update key, or {PASSWORD} is not its password."
        return signature_problem(sample, signature.read_text(encoding="utf-8"), _config(tree)["plugins"]["updater"]["pubkey"])


def _installer(tree: Path) -> Path:
    target = Path(os.environ.get("CARGO_TARGET_DIR") or tree / "src-tauri" / "target")
    return target / "release" / "bundle" / "nsis" / f"Neyvia_{_config(tree)['version']}_x64-setup.exe"


def build(tree: Path) -> None:
    """Build the installer. The interface, npm's packages and every crate run code of their own here and could read the key."""
    kept = {name: value for name, value in os.environ.items() if not name.upper().startswith("TAURI_SIGNING_")}
    env = {"NEYVIA_BUILD_PYTHON": sys.executable, **kept, "CARGO_ENCODED_RUSTFLAGS": _hidden_paths(tree)}
    # Told to make update files, Tauri asks for the key. sign() makes the one that is needed.
    unsigned = json.dumps({"bundle": {"createUpdaterArtifacts": False}})
    if _tauri(tree, env, "build", "--bundles", "nsis", "--config", unsigned) != 0:
        raise SystemExit("The desktop build failed. The reason is above.")


def sign(tree: Path) -> Path:
    """Sign the installer that is already built. Only Tauri's own tool runs with the key."""
    env, installer = signing_env(), _installer(tree)
    if not installer.is_file():
        raise SystemExit(f"There is no {installer.name} in {installer.parent}. Build it first.")
    signature = Path(f"{installer}.sig")
    signature.unlink(missing_ok=True)
    # The tool's own output stays out of the log: it is about the key.
    if _tauri(tree, env, "signer", "sign", str(installer), quiet=True) != 0 or not signature.is_file():
        raise SystemExit(f"The key could not sign: {KEY} is not a Tauri update key, or {PASSWORD} is not its password.")
    return signature


def release_files(tree: Path, notes: str = "") -> list[Path]:
    """Check the built installer as an installed app would, and write latest.json beside it."""
    config = _config(tree)
    version, updater = config["version"], config["plugins"]["updater"]
    installer = _installer(tree)
    folder = installer.parent
    signature = Path(f"{installer}.sig")
    if not installer.is_file() or not signature.is_file():
        raise SystemExit(f"No signed installer for {version} in {folder}. Build and sign it first.")
    signed = signature.read_text(encoding="utf-8").strip()
    problem = signature_problem(installer, signed, updater["pubkey"])
    if problem:
        raise SystemExit(f"{installer.name} cannot be released. {problem}")
    # Apps read .../releases/latest/download/latest.json; the installer it names stays at its own release's address.
    releases = updater["endpoints"][0].removesuffix("latest/download/latest.json")
    latest = folder / "latest.json"
    latest.write_text(json.dumps({
        "version": version,
        "notes": notes or f"Neyvia {version}",
        "pub_date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "platforms": {"windows-x86_64": {"signature": signed, "url": f"{releases}download/neyvia-v{version}/{installer.name}"}},
    }, indent=2) + "\n", encoding="utf-8")
    return [installer, signature, latest]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tree", type=Path, default=Path(__file__).resolve().parents[1], help="checkout to build (default: this one)")
    only = parser.add_mutually_exclusive_group()
    only.add_argument("--check-key", action="store_true", help="only check that installed apps trust the key")
    only.add_argument("--build", action="store_true", help="only build the installer; needs no key")
    only.add_argument("--sign", action="store_true", help="only sign the installer that is already built")
    only.add_argument("--no-build", action="store_true", help="use the installer that is already built and signed")
    parser.add_argument("--notes", default="", help="what the app says about this version")
    args = parser.parse_args()
    tree = args.tree.resolve()
    if args.check_key:
        problem = check_key(tree)
        print(problem or "Installed apps trust this key.")
        return 1 if problem else 0
    apart = set_version.problems(tree)
    if apart:
        raise SystemExit("\n".join(apart))
    if args.build:
        build(tree)
        print(_installer(tree))
        return 0
    if args.sign:
        print(sign(tree))
        return 0
    if not args.no_build:
        signing_env()  # a missing key is said before the long build, not after it
        build(tree)
        sign(tree)
    for path in release_files(tree, args.notes):
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
