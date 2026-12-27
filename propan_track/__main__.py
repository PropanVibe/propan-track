"""Shared entry point for the isolated system interpreter."""

from pathlib import Path
import sys

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
import propan_track as app


def revision():
    import subprocess

    if (root / ".git").exists() and Path("/usr/bin/git").is_file():
        def git(*args):
            return subprocess.run(["/usr/bin/git", "-C", root, *args],
                                  capture_output=True, text=True)
        head = git("rev-parse", "--verify", "HEAD")
        if not head.returncode and not git("diff", "--quiet", "HEAD", "--").returncode:
            return head.stdout.strip()
    return "unknown"


def run():
    if sys.argv[1:] == ["--version"]:
        print(app.__version__)
    elif sys.argv[1:] == ["--diagnose-launch"]:
        mode = "package" if root == Path("/usr/share/propan-track") else "source"
        print(f"{app.APP_ID} {app.__version__} mode={mode}\npython={sys.executable}"
              f"\nmodule={app.__file__}\nrevision={revision()}")
    else:
        from propan_track.ui.app import main
        return main(sys.argv)


if __name__ == "__main__":
    raise SystemExit(run())
