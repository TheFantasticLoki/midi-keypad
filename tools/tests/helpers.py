"""Shared helpers for the tool tests: import the tools, run their CLIs in-process."""
import contextlib
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

TOOLS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
REPO = os.path.dirname(TOOLS)


def load_tool(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(TOOLS, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_cli(module, *args, stdin=""):
    """Run module.main() with argv; returns (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with mock.patch.object(sys, "argv", [module.__name__] + [str(a) for a in args]), \
            mock.patch.object(sys, "stdin", io.StringIO(stdin)), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            module.main()
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    return code, out.getvalue(), err.getvalue()


def read(path, mode="r"):
    with open(path, mode) as f:
        return f.read()


def jdk_tool(name):
    for home in (os.environ.get("JAVA_HOME"),):
        if home and os.path.exists(os.path.join(home, "bin", name)):
            return os.path.join(home, "bin", name)
    return shutil.which(name)


requires_keytool = unittest.skipUnless(jdk_tool("keytool"), "keytool (JDK) not found")


def make_keystore(path, password, *aliases, keysize=2048):
    for alias in aliases:
        subprocess.run([jdk_tool("keytool"), "-genkeypair", "-keystore", path,
                        "-storetype", "PKCS12", "-alias", alias, "-keyalg", "RSA",
                        "-keysize", str(keysize), "-validity", "2", "-dname", f"CN={alias}",
                        "-storepass", password, "-keypass", password],
                       check=True, capture_output=True)
