"""Checked subprocess invocation shared by the adapters and timer."""
import subprocess


def command(*args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=5)
    if result.returncode:
        raise ValueError(result.stderr.strip() or result.stdout.strip() or f"{args[0]} failed")
    return result.stdout
