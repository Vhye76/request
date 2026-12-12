import logging
import subprocess

log = logging.getLogger("runner")


def run(cmd, timeout=None):
    log.debug("running %s", " ".join(str(c) for c in cmd))
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    log.debug("exit %d from %s", proc.returncode, cmd[0])
    return proc


def failure(proc, limit=400):
    return "rc=%d: %s" % (proc.returncode, ((proc.stdout or "") + (proc.stderr or "")).strip()[-limit:])
