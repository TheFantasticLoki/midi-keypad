#!/usr/bin/env python3
"""Create, store and select the keys that sign midi-keypad APKs.

Keystores live outside the repository, in your user config folder (override with
$MIDI_KEYPAD_KEYS_DIR). Their passwords live in the system keyring (GNOME Keyring or
KWallet via Secret Service, macOS Keychain, Windows Credential Manager), never in the repo
or in an .env file. If no keyring is available, use --store none: you're asked for the
password at build time instead.

Typical use:
  tools/keys.py create dev                 # a key for testing release builds locally
  tools/keys.py use dev --for release      # this checkout signs release builds with it
  tools/keys.py build release              # or: ./gradlew assembleRelease (IDE too)
  tools/keys.py create release             # the key published releases are signed with
  tools/keys.py ci release                 # copy it into the GitHub Actions secrets
  tools/keys.py import old ~/old.jks       # take over a key from a previous maintainer

Debug builds work with no setup: Android signs them with this machine's debug key.
Needs Python 3.8+ and keytool (it comes with the JDK). The "keyring" Python package is
used when installed; on Linux, secret-tool (libsecret) also works, on macOS the built-in
"security" command.
"""
import argparse
import base64
import datetime
import getpass
import json
import os
import re
import secrets
import shutil
import subprocess
import sys

SERVICE = "midi-keypad-signing"
REPO = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
LOCAL_PROPERTIES = os.path.join(REPO, "local.properties")
BUILD_TYPES = ("debug", "release")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


class KeyError_(Exception):
    pass


def fail(message):
    print(f"keys.py: {message}", file=sys.stderr)
    sys.exit(1)


# ---------------------------------------------------------------- where keys live
def keys_dir():
    if os.environ.get("MIDI_KEYPAD_KEYS_DIR"):
        return os.environ["MIDI_KEYPAD_KEYS_DIR"]
    if sys.platform == "win32":
        base = os.environ.get("APPDATA", os.path.expanduser("~"))
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config"))
    return os.path.join(base, "midi-keypad", "keys")


def key_paths(name):
    d = keys_dir()
    return os.path.join(d, name + ".p12"), os.path.join(d, name + ".json")


def load_key(name):
    keystore, meta_path = key_paths(name)
    if not os.path.exists(meta_path):
        known = ", ".join(all_keys()) or "none yet"
        raise KeyError_(f"no key named '{name}' (known: {known}); see tools/keys.py create --help")
    with open(meta_path) as f:
        meta = json.load(f)
    meta["name"], meta["keystore"] = name, keystore
    return meta


def all_keys():
    d = keys_dir()
    if not os.path.isdir(d):
        return []
    return sorted(f[:-5] for f in os.listdir(d) if f.endswith(".json"))


def check_name(name):
    if not NAME_RE.match(name):
        fail(f"'{name}' isn't a usable key name: letters, digits, '.', '_' and '-' only")


# ---------------------------------------------------------------- password stores
class KeyringStore:
    """The cross-platform 'keyring' package (pip install keyring)."""
    name = "keyring"

    @staticmethod
    def available():
        try:
            import keyring
            from keyring.backends import fail as fail_backend
        except ImportError:
            return False
        backend = keyring.get_keyring()
        if isinstance(backend, fail_backend.Keyring):
            return False
        if hasattr(backend, "backends") and not backend.backends:  # empty chainer
            return False
        return True

    @staticmethod
    def get(name):
        import keyring
        return keyring.get_password(SERVICE, name)

    @staticmethod
    def set(name, value):
        import keyring
        keyring.set_password(SERVICE, name, value)

    @staticmethod
    def delete(name):
        import keyring
        try:
            keyring.delete_password(SERVICE, name)
        except keyring.errors.PasswordDeleteError:
            pass


class SecretToolStore:
    """Linux Secret Service through libsecret's secret-tool. The same attributes as the
    keyring package, so entries made by either are found by both."""
    name = "secret-tool"

    @staticmethod
    def available():
        return sys.platform.startswith("linux") and shutil.which("secret-tool") is not None

    @staticmethod
    def get(name):
        r = subprocess.run(["secret-tool", "lookup", "service", SERVICE, "username", name],
                           capture_output=True, text=True)
        return r.stdout if r.returncode == 0 and r.stdout else None

    @staticmethod
    def set(name, value):
        subprocess.run(["secret-tool", "store", "--label", f"{SERVICE}: {name}",
                        "service", SERVICE, "username", name],
                       input=value, text=True, check=True)

    @staticmethod
    def delete(name):
        subprocess.run(["secret-tool", "clear", "service", SERVICE, "username", name])


class MacKeychainStore:
    name = "security"

    @staticmethod
    def available():
        return sys.platform == "darwin" and shutil.which("security") is not None

    @staticmethod
    def get(name):
        r = subprocess.run(["security", "find-generic-password", "-s", SERVICE, "-a", name,
                            "-w"], capture_output=True, text=True)
        return r.stdout.rstrip("\n") if r.returncode == 0 else None

    @staticmethod
    def set(name, value):
        # -w takes the value as an argument; it is visible to other processes of this
        # user for the moment the command runs.
        subprocess.run(["security", "add-generic-password", "-U", "-s", SERVICE, "-a", name,
                        "-w", value], check=True, capture_output=True)

    @staticmethod
    def delete(name):
        subprocess.run(["security", "delete-generic-password", "-s", SERVICE, "-a", name],
                       capture_output=True)


class NoStore:
    """Nothing is stored: the password is asked for when building."""
    name = "none"

    @staticmethod
    def available():
        return True

    @staticmethod
    def get(name):
        return None

    @staticmethod
    def set(name, value):
        pass

    @staticmethod
    def delete(name):
        pass


STORES = {s.name: s for s in (KeyringStore, SecretToolStore, MacKeychainStore, NoStore)}


def pick_store(requested):
    if requested != "auto":
        store = STORES[requested]
        if not store.available():
            fail(f"password store '{requested}' isn't available on this machine")
        return store
    for store in (KeyringStore, SecretToolStore, MacKeychainStore):
        if store.available():
            return store
    print("No system keyring found (install the 'keyring' Python package, or secret-tool "
          "on Linux). The password won't be stored; you'll be asked for it when building.",
          file=sys.stderr)
    return NoStore


def env_var(name):
    return "MIDI_KEYPAD_KEY_SECRET_" + re.sub(r"[^A-Za-z0-9]", "_", name).upper()


def get_secret(meta, interactive):
    """Store and key password for a key: environment, then its store, then a prompt."""
    raw = os.environ.get(env_var(meta["name"]))
    if raw is None:
        raw = STORES.get(meta.get("store"), NoStore).get(meta["name"])
    if raw is None:
        if not interactive or not sys.stdin.isatty():
            raise KeyError_(
                f"the password for key '{meta['name']}' isn't stored ({meta.get('store')}). "
                f"Build with tools/keys.py build, which asks for it, or set {env_var(meta['name'])}")
        password = getpass.getpass(f"Password for key '{meta['name']}': ")
        return dict(storePassword=password, keyPassword=password)
    try:
        secret = json.loads(raw)
    except ValueError:
        secret = dict(storePassword=raw, keyPassword=raw)
    return secret


# ---------------------------------------------------------------- keytool
def keytool():
    for home in (os.environ.get("JAVA_HOME"), find_jdk()):
        if home:
            exe = os.path.join(home, "bin", "keytool.exe" if os.name == "nt" else "keytool")
            if os.path.exists(exe):
                return exe
    exe = shutil.which("keytool")
    if not exe:
        fail("keytool not found: install a JDK (17 recommended) or set JAVA_HOME")
    return exe


def run_keytool(args, password, check=True):
    env = dict(os.environ, MK_STOREPASS=password)
    r = subprocess.run([keytool()] + args, env=env, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise KeyError_((r.stdout + r.stderr).strip().splitlines()[-1]
                        if (r.stdout + r.stderr).strip() else "keytool failed")
    return r


def inspect_keystore(path, password, alias=None):
    """(alias, SHA-256 fingerprint, valid-until) of the key entry in a keystore."""
    args = ["-list", "-v", "-keystore", path, "-storepass:env", "MK_STOREPASS"]
    if alias:
        args += ["-alias", alias]
    out = run_keytool(args, password).stdout
    aliases = re.findall(r"^Alias name: (.+)$", out, re.M)
    keys = [a for a, kind in zip(aliases, re.findall(r"^Entry type: (.+)$", out, re.M))
            if kind.strip() == "PrivateKeyEntry"]
    if not keys:
        raise KeyError_("the keystore has no private key entry")
    if len(keys) > 1 and not alias:
        raise KeyError_(f"the keystore holds several keys ({', '.join(keys)}); pick one with --alias")
    fingerprint = re.search(r"SHA256: ([0-9A-F:]+)", out)
    until = re.search(r"until: (.+)$", out, re.M)
    return (keys[0].strip(), fingerprint.group(1) if fingerprint else "?",
            until.group(1).strip() if until else "?")


def save_key(name, keystore_src, alias, fingerprint, until, store, secret, created_by):
    keystore, meta_path = key_paths(name)
    os.makedirs(os.path.dirname(keystore), exist_ok=True)
    if os.path.abspath(keystore_src) != os.path.abspath(keystore):
        shutil.copyfile(keystore_src, keystore)
    try:
        os.chmod(keystore, 0o600)
    except OSError:
        pass
    store.set(name, json.dumps(secret))
    with open(meta_path, "w") as f:
        json.dump(dict(alias=alias, sha256=fingerprint, validUntil=until, store=store.name,
                       added=datetime.date.today().isoformat(), source=created_by), f, indent=2)
    return keystore


# ---------------------------------------------------------------- local.properties
def read_selection():
    selection = {}
    if os.path.exists(LOCAL_PROPERTIES):
        with open(LOCAL_PROPERTIES) as f:
            lines = f.read().splitlines()
        for line in lines:
            m = re.match(r"\s*signing\.(debug|release)\s*=\s*(.*?)\s*$", line)
            if m:
                selection[m.group(1)] = m.group(2)
    return selection


def write_selection(build_type, name):
    lines = []
    if os.path.exists(LOCAL_PROPERTIES):
        with open(LOCAL_PROPERTIES) as f:
            lines = f.read().splitlines()
    lines = [l for l in lines if not re.match(rf"\s*signing\.{build_type}\s*=", l)]
    if name:
        lines.append(f"signing.{build_type}={name}")
    with open(LOCAL_PROPERTIES, "w") as f:
        f.write("\n".join(lines) + ("\n" if lines else ""))


# ---------------------------------------------------------------- JDK for builds
def find_jdk():
    """A JDK 17 for Gradle 8.0 / AGP 8.0, which can't run on newer JDKs."""
    candidates = []
    if sys.platform.startswith("linux"):
        candidates += sorted(glob_dirs("/usr/lib/jvm/*17*"))
    elif sys.platform == "darwin":
        candidates += [d + "/Contents/Home" for d in glob_dirs("/Library/Java/JavaVirtualMachines/*17*")]
    elif os.name == "nt":
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),):
            candidates += glob_dirs(os.path.join(base, "*", "jdk-17*"))
    return next((c for c in candidates if os.path.exists(os.path.join(c, "bin"))), None)


def glob_dirs(pattern):
    import glob
    return [d for d in glob.glob(pattern) if os.path.isdir(d)]


# ---------------------------------------------------------------- commands
def cmd_create(args):
    check_name(args.name)
    keystore, meta_path = key_paths(args.name)
    if os.path.exists(meta_path) or os.path.exists(keystore):
        fail(f"key '{args.name}' already exists ({keystore})")
    store = pick_store(args.store)
    if store is NoStore:
        password = getpass.getpass("Choose a password for the new key (6+ characters): ")
        if len(password) < 6 or password != getpass.getpass("Again: "):
            fail("passwords were too short or didn't match")
    else:
        password = secrets.token_urlsafe(24)
    os.makedirs(os.path.dirname(keystore), exist_ok=True)
    dname = args.dname or f"CN=midi-keypad {args.name}"
    run_keytool(["-genkeypair", "-keystore", keystore, "-storetype", "PKCS12",
                 "-alias", args.alias, "-keyalg", "RSA", "-keysize", str(args.keysize),
                 "-validity", str(args.years * 365), "-dname", dname,
                 "-storepass:env", "MK_STOREPASS", "-keypass:env", "MK_STOREPASS"], password)
    alias, fingerprint, until = inspect_keystore(keystore, password, args.alias)
    save_key(args.name, keystore, alias, fingerprint, until, store,
             dict(storePassword=password, keyPassword=password), "created")
    print(f"Created key '{args.name}'\n  keystore: {keystore}\n  password: in {store.name}\n"
          f"  SHA-256:  {fingerprint}\n  valid until {until}")
    print("\nBack it up: if this is a key you'll publish with, losing it means no update can "
          "ever install over the published app. Copy the keystore somewhere safe and keep "
          f"the password with it (tools/keys.py password {args.name} shows it).")


def cmd_import(args):
    check_name(args.name)
    if not os.path.exists(args.file):
        fail(f"{args.file} doesn't exist")
    keystore, meta_path = key_paths(args.name)
    if os.path.exists(meta_path):
        fail(f"key '{args.name}' already exists")
    store_password = os.environ.get("MK_IMPORT_PASSWORD") or getpass.getpass(
        f"Keystore password for {args.file}: ")
    try:
        alias, fingerprint, until = inspect_keystore(args.file, store_password, args.alias)
    except KeyError_ as e:
        fail(f"can't read {args.file}: {e}")
    key_password = store_password
    if args.separate_key_password:
        key_password = getpass.getpass(f"Password for key '{alias}': ")
    store = pick_store(args.store)
    save_key(args.name, args.file, alias, fingerprint, until, store,
             dict(storePassword=store_password, keyPassword=key_password), "imported")
    print(f"Imported '{args.name}' (alias {alias}, SHA-256 {fingerprint}); copied to "
          f"{keystore}, password {"not stored (asked when building)" if store is NoStore else "in " + store.name}. The original file was left where it was.")


def cmd_list(args):
    selection = read_selection()
    names = all_keys()
    print(f"Keys in {keys_dir()}:")
    if not names:
        print("  (none) - tools/keys.py create NAME")
    for name in names:
        meta = load_key(name)
        used = [bt for bt in BUILD_TYPES if selection.get(bt) == name]
        print(f"  {name:12} alias {meta['alias']:12} password in {meta['store']:11} "
              f"valid until {meta.get('validUntil', '?')}"
              + (f"   <- {', '.join(used)} builds" if used else ""))
        print(f"  {'':12} SHA-256 {meta['sha256']}")
    print("\nThis checkout signs:")
    for bt in BUILD_TYPES:
        default = "this machine's Android debug key" if bt == "debug" else "nothing (unsigned APK)"
        print(f"  {bt:8} {selection.get(bt) or default}")


def cmd_use(args):
    if args.name and not args.clear:
        load_key(args.name)
    for bt in BUILD_TYPES if args.for_ == "both" else (args.for_,):
        write_selection(bt, None if args.clear else args.name)
        print(f"{bt} builds: {'default' if args.clear else args.name} (saved in local.properties)")


def cmd_password(args):
    secret = get_secret(load_key(args.name), interactive=False)
    print(secret["storePassword"])
    if secret["keyPassword"] != secret["storePassword"]:
        print(f"key password: {secret['keyPassword']}")


def cmd_gradle(args):
    """Used by app/build.gradle: signing details as JSON on stdout."""
    try:
        meta = load_key(args.name)
        secret = get_secret(meta, interactive=False)
    except KeyError_ as e:
        print(str(e), file=sys.stderr)
        sys.exit(2)
    json.dump(dict(storeFile=meta["keystore"], keyAlias=meta["alias"], **secret), sys.stdout)


def cmd_build(args):
    selection = read_selection()
    build_types = BUILD_TYPES if args.type == "all" else (args.type,)
    env = dict(os.environ)
    gradle_args = []
    for bt in build_types:
        name = args.key or selection.get(bt)
        if not name:
            if bt == "release":
                print("No key selected for release builds: the APK will be unsigned. "
                      "tools/keys.py use NAME --for release picks one.", file=sys.stderr)
            continue
        meta = load_key(name)
        gradle_args.append(f"-Psigning.{bt}={name}")
        if STORES.get(meta["store"], NoStore).get(name) is None:
            env[env_var(name)] = json.dumps(get_secret(meta, interactive=True))
    if not env.get("JAVA_HOME"):
        jdk = find_jdk()
        if jdk:
            env["JAVA_HOME"] = jdk
    tasks = [f"assemble{bt.capitalize()}" for bt in build_types]
    gradlew = os.path.join(REPO, "gradlew.bat" if os.name == "nt" else "gradlew")
    print("+", " ".join([os.path.basename(gradlew)] + tasks + gradle_args), file=sys.stderr)
    r = subprocess.run([gradlew] + tasks + gradle_args + args.gradle_args, cwd=REPO, env=env)
    if r.returncode != 0:
        sys.exit(r.returncode)
    for bt in build_types:
        out = os.path.join(REPO, "app", "build", "outputs", "apk", bt)
        for f in sorted(os.listdir(out)) if os.path.isdir(out) else []:
            if f.endswith(".apk"):
                print(os.path.relpath(os.path.join(out, f)))


def parse_github_remote(url):
    """OWNER/NAME from an https or ssh GitHub remote URL, else None."""
    m = re.match(r"^(?:https://(?:[^@/]+@)?github\.com/|git@github\.com:|ssh://git@github\.com/)"
                 r"([^/]+)/([^/]+?)(?:\.git)?/?$", url.strip())
    return f"{m.group(1)}/{m.group(2)}" if m else None


def origin_repo():
    """The repository this checkout pushes to. Deliberately the 'origin' remote: in a fork,
    gh's default can be the parent project, and its secrets aren't yours to set."""
    r = subprocess.run(["git", "-C", REPO, "remote", "get-url", "origin"],
                       capture_output=True, text=True)
    return parse_github_remote(r.stdout) if r.returncode == 0 else None


def cmd_ci(args):
    meta = load_key(args.name)
    secret = get_secret(meta, interactive=True)
    with open(meta["keystore"], "rb") as f:
        keystore_base64 = base64.b64encode(f.read()).decode()
    values = {
        "RELEASE_KEYSTORE_BASE64": keystore_base64,
        "RELEASE_KEYSTORE_PASSWORD": secret["storePassword"],
        "RELEASE_KEY_ALIAS": meta["alias"],
        "RELEASE_KEY_PASSWORD": secret["keyPassword"],
    }
    if args.print:
        for k, v in values.items():
            print(f"{k}={v}")
        return
    if not shutil.which("gh"):
        fail("the GitHub CLI (gh) isn't installed; use --print and add the secrets by hand")
    repo = args.repo or origin_repo()
    if not repo:
        fail("couldn't tell which GitHub repository to use (no GitHub 'origin' remote); "
             "pass --repo OWNER/NAME")
    if not args.yes:
        source = "" if args.repo else " (your 'origin' remote; --repo picks another)"
        answer = input(f"Set the 4 release-signing secrets on {repo}{source} from key '{args.name}' "
                       f"(SHA-256 {meta['sha256'][:23]}...)? Existing values are replaced. [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            fail("cancelled")
    for k, v in values.items():
        subprocess.run(["gh", "secret", "set", k, "--repo", repo], input=v, text=True,
                       check=True)
    print(f"Done. Pushing a tag like v1.0.0 now publishes a release signed with '{args.name}'.")


def cmd_remove(args):
    meta = load_key(args.name)
    STORES.get(meta["store"], NoStore).delete(args.name)
    _, meta_path = key_paths(args.name)
    os.remove(meta_path)
    for bt, name in read_selection().items():
        if name == args.name:
            write_selection(bt, None)
    if args.delete_file:
        answer = input(f"Permanently delete {meta['keystore']}? Anything signed with it can "
                       f"never be updated again. Type the key name to confirm: ")
        if answer.strip() != args.name:
            fail("not deleted; the password was already forgotten, the keystore file is kept")
        os.remove(meta["keystore"])
        print(f"Deleted key '{args.name}'.")
    else:
        kept = meta["keystore"] + ".removed-" + datetime.date.today().isoformat()
        os.replace(meta["keystore"], kept)
        print(f"Forgot key '{args.name}'. The keystore was kept as {kept}.")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 epilog=__doc__.split("\n\n", 1)[1],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    store_choice = dict(choices=["auto"] + list(STORES), default="auto",
                        help="where the password is kept (default: the system keyring)")

    p = sub.add_parser("create", help="make a new signing key")
    p.add_argument("name", help="e.g. dev or release")
    p.add_argument("--alias", default="midi-keypad")
    p.add_argument("--dname", help='certificate subject, default "CN=midi-keypad NAME"')
    p.add_argument("--years", type=int, default=30, help="validity (default 30)")
    p.add_argument("--keysize", type=int, default=4096, help="RSA key size (default 4096)")
    p.add_argument("--store", **store_choice)
    p.set_defaults(func=cmd_create)

    p = sub.add_parser("import", help="add an existing keystore (.jks / .p12 / .keystore)")
    p.add_argument("name")
    p.add_argument("file")
    p.add_argument("--alias", help="needed when the keystore holds several keys")
    p.add_argument("--separate-key-password", action="store_true",
                   help="the key's password differs from the keystore's (old JKS files)")
    p.add_argument("--store", **store_choice)
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("list", help="show keys and which this checkout uses")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("use", help="pick the key this checkout signs builds with")
    p.add_argument("name", nargs="?")
    p.add_argument("--for", dest="for_", choices=list(BUILD_TYPES) + ["both"], default="release")
    p.add_argument("--clear", action="store_true", help="go back to the default")
    p.set_defaults(func=cmd_use)

    p = sub.add_parser("build", help="run Gradle with the selected keys")
    p.add_argument("type", choices=list(BUILD_TYPES) + ["all"], nargs="?", default="release")
    p.add_argument("--key", help="use this key instead of the selected one")
    p.add_argument("gradle_args", nargs="*", help="passed to Gradle (after --)")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("ci", help="put a key into the GitHub Actions release secrets")
    p.add_argument("name")
    p.add_argument("--repo", help="OWNER/NAME (default: this checkout's GitHub repository)")
    p.add_argument("--print", action="store_true", help="print the values instead")
    p.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    p.set_defaults(func=cmd_ci)

    p = sub.add_parser("password", help="show a key's password (for backups)")
    p.add_argument("name")
    p.set_defaults(func=cmd_password)

    p = sub.add_parser("remove", help="forget a key (the keystore file is kept unless asked)")
    p.add_argument("name")
    p.add_argument("--delete-file", action="store_true")
    p.set_defaults(func=cmd_remove)

    p = sub.add_parser("gradle", help=argparse.SUPPRESS)
    p.add_argument("name")
    p.set_defaults(func=cmd_gradle)

    args = ap.parse_args()
    try:
        args.func(args)
    except KeyError_ as e:
        fail(str(e))
    except subprocess.CalledProcessError as e:
        fail(f"{e.cmd[0]} failed (exit {e.returncode})")


if __name__ == "__main__":
    main()
