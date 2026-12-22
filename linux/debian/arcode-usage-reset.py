#!/usr/bin/env python3
# Author: workb  date: 2026-12-22
# Linux port of FocusCode's usage-reset logic for qwenpaw (Arcode / opencode).
#
# Core idea (from C:\Users\包孝忠\AppData\Local\Temp\focuscode-usage-reset-*.ps1):
#   opencode.ai free gateway rate-limits by anonymous identity + exit IP, and the
#   free window moves between exits. A real CLI probe in an isolated XDG dir is the
#   only authoritative test (raw HTTP probes disagree with real clients). Rotate
#   WARP *registration* (delete+new, not just disconnect/connect) until a fresh
#   exit passes ConfirmUsage (2 consecutive real-client successes); fall back to
#   Tor NEWNYM if WARP is exhausted.
#
# Usage:
#   arcode-usage-reset.py probe          # probe current exit, print OK/LIMITED
#   arcode-usage-reset.py rotate         # rotate WARP registration once, probe
#   arcode-usage-reset.py reset          # full reset loop (WARP -> Tor fallback)
#   arcode-usage-reset.py clear-auth     # clear auth.json + auth-reset marker
import json, os, secrets, random, shutil, sqlite3, subprocess, sys, time

HOME = os.path.expanduser("~")
DATA = os.path.join(HOME, ".local", "share", "opencode")
STATE = os.path.join(HOME, ".local", "state", "opencode")
DB = os.path.join(DATA, "opencode.db")
FP = os.path.join(DATA, "larpcode-fingerprint.json")
MODE_FILE = os.path.join(HOME, ".config", "arcode-egress")
PROBE_CLI = os.path.join(HOME, ".local", "lib", "oc227", "opencode")
PROBE_ROOT = "/tmp/arcode-usage-probe"
MODEL = "opencode/deepseek-v4.1-flash-free"
PROMPT = "Reply with exactly FC_OK and nothing else."

UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) Gecko/20100101 Firefox/132.0",
]


def run(cmd, env=None, timeout=90):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None


def trace_ip(proxy):
    r = run(["curl", "-s", "--max-time", "10", "-x", proxy,
             "https://www.cloudflare.com/cdn-cgi/trace"], timeout=15)
    if not r or r.returncode != 0:
        return None
    for line in r.stdout.splitlines():
        if line.startswith("ip="):
            return line[3:].strip()
    return None


def warp_cli(*args):
    return run(["warp-cli", "--accept-tos", "--no-ansi", *list(args)], timeout=30)


def rotate_fingerprint():
    d = {
        "nonce": secrets.token_hex(32),
        "ua": random.choice(UA_POOL),
        "clientLabel": "oc-" + secrets.token_hex(6),
        "stamped": int(time.time() * 1000),
    }
    with open(FP, "w") as f:
        json.dump(d, f)
    return d["clientLabel"]


def clear_auth():
    auth = os.path.join(DATA, "auth.json")
    if os.path.exists(auth):
        os.remove(auth)
        print("  removed", auth)
    os.makedirs(STATE, exist_ok=True)
    with open(os.path.join(STATE, "focuscode-auth-reset"), "w") as f:
        f.write("")
    print("  queued auth purge marker")


def wipe_db():
    if not os.path.exists(DB):
        return
    backup_dir = os.path.join(DATA, "session-backups")
    os.makedirs(backup_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    shutil.copy2(DB, os.path.join(backup_dir, "reset-%s.db" % stamp))
    c = sqlite3.connect(DB)
    for t in ["part", "message", "event", "event_sequence", "session",
              "project", "project_directory", "permission", "todo",
              "session_context_epoch", "session_input", "session_message",
              "session_share", "workspace"]:
        try:
            c.execute("DELETE FROM %s" % t)
        except Exception:
            pass
    c.commit()
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    c.close()
    print("  db wiped + checkpoint ok")


def test_usage(proxy):
    """Real CLI probe in isolated XDG dir. Returns True/False/None."""
    if not os.path.isfile(PROBE_CLI):
        return None
    shutil.rmtree(PROBE_ROOT, ignore_errors=True)
    for d in ("data", "config", "state", "cache"):
        os.makedirs(os.path.join(PROBE_ROOT, d), exist_ok=True)
    env = os.environ.copy()
    env.update({
        "XDG_DATA_HOME": os.path.join(PROBE_ROOT, "data"),
        "XDG_CONFIG_HOME": os.path.join(PROBE_ROOT, "config"),
        "XDG_STATE_HOME": os.path.join(PROBE_ROOT, "state"),
        "XDG_CACHE_HOME": os.path.join(PROBE_ROOT, "cache"),
    })
    if proxy:
        env.update({
            "HTTPS_PROXY": proxy, "HTTP_PROXY": proxy, "ALL_PROXY": proxy,
            "NO_PROXY": "127.0.0.1,localhost,::1",
            "no_proxy": "127.0.0.1,localhost,::1",
        })
    else:
        for k in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY"):
            env.pop(k, None)
    r = run([PROBE_CLI, "run", "--standalone", "-m", MODEL, PROMPT], env=env, timeout=90)
    if r is None:
        return None
    text = r.stdout + "\n" + r.stderr
    if "Free usage limit" in text or "FreeUsageLimitError" in text or "free usage limit" in text:
        return False
    if r.returncode == 0 and "FC_OK" in text:
        return True
    return None


def confirm_usage(proxy):
    successes = 0
    for _ in range(3):
        res = test_usage(proxy)
        if res is None:
            return None
        if res:
            successes += 1
            if successes >= 2:
                return True
            continue
        if successes == 0:
            print("    free usage still limited here...")
    return False


def warp_rotate():
    warp_cli("disconnect")
    warp_cli("registration", "delete")
    r = warp_cli("registration", "new")
    if r is None or r.returncode != 0:
        time.sleep(8)
        r = warp_cli("registration", "new")
    if r is None or r.returncode != 0:
        return None, "WARP refused new registration"
    warp_cli("connect")
    # wait until connected with an address
    for _ in range(12):
        ip = trace_ip("http://127.0.0.1:18082")
        if ip:
            return ip, None
        time.sleep(2)
    return None, "WARP connected but no address in time"


def tor_newnym():
    """Rotate Tor exit via control port 9151 using cookie auth.

    This Tor instance does not send a startup banner on the control port, so
    we MUST send AUTHENTICATE directly without waiting for a banner first.
    """
    import socket
    cookie = os.path.join(os.path.expanduser("~"), ".local", "share",
                          "opencode", "tor", "tordata", "control_auth_cookie")
    if not os.path.isfile(cookie):
        cookie = "/run/tor/control.authcookie"
    hexck = open(cookie, "rb").read().hex() if os.path.isfile(cookie) else ""
    try:
        s = socket.create_connection(("127.0.0.1", 9151), timeout=5)
        s.settimeout(4)
        cmd = ("AUTHENTICATE " + hexck + "\r\n") if hexck else "AUTHENTICATE\r\n"
        s.sendall(cmd.encode())
        resp = s.recv(4096).decode(errors="replace")
        if "250" not in resp:
            return None, "Tor auth rejected: %s" % resp.strip()
        s.sendall(b"SIGNAL NEWNYM\r\n")
        resp2 = s.recv(4096).decode(errors="replace")
        s.close()
        if "250" not in resp2:
            return None, "Tor NEWNYM rejected: %s" % resp2.strip()
    except Exception as e:
        return None, "Tor control failed: %s" % e
    # give Tor a moment to build a fresh circuit
    time.sleep(2)
    ip = trace_ip("http://127.0.0.1:18081")
    return (ip, None) if ip else (None, "Tor no address")


def do_reset(verbose=True):
    """Full reset loop: clear auth/kv + wipe db + rotate fingerprint, then
    rotate WARP registration and fall back to Tor NEWNYM until a real CLI
    probe confirms free usage works. Returns (mode, ip) or (None, None).
    """
    def say(*a):
        if verbose:
            print(*a, flush=True)

    proxy = "http://127.0.0.1:18082"
    say("== clear auth + wipe + rotate fingerprint ==")
    clear_auth()
    wipe_db()
    say("fingerprint:", rotate_fingerprint())
    before = trace_ip(proxy)
    say("before:", before)

    say("== confirm current exit ==")
    if confirm_usage(proxy) is True:
        say("OK: free usage works on current exit")
        with open(MODE_FILE, "w") as f:
            f.write("warp\n")
        return "warp", before

    for attempt in range(1, 5):
        say("== WARP registration attempt %d/4 ==" % attempt)
        if attempt > 1:
            backoff = int(4 * (2 ** (attempt - 2)) + random.randint(0, 3))
            say("  waiting %ds for rate-limit window" % backoff)
            time.sleep(backoff)
        ip, err = warp_rotate()
        if err:
            say("  ", err)
            continue
        say("  new ip:", ip)
        res = confirm_usage(proxy)
        say("  confirm:", res)
        if res is True:
            say("OK: free usage works on", ip)
            with open(MODE_FILE, "w") as f:
                f.write("warp\n")
            return "warp", ip

    say("== WARP exhausted, Tor NEWNYM fallback ==")
    for attempt in range(1, 5):
        ip, err = tor_newnym()
        say("  tor attempt %d: %s %s" % (attempt, ip, err or ""))
        if not ip:
            continue
        res = confirm_usage("http://127.0.0.1:18081")
        say("  confirm:", res)
        if res is True:
            say("OK: free usage works via Tor", ip)
            with open(MODE_FILE, "w") as f:
                f.write("tor\n")
            return "tor", ip
        time.sleep(3)

    say("BLOCKED: no usable exit found")
    return None, None


def auto_loop(interval=300):
    """429 auto-trigger daemon: periodically probe current exit with a real
    CLI; on 429/free-limit, run do_reset() to rotate exits until free usage
    recovers, then leave arcode-egress pointed at the working exit.
    """
    log = os.path.join(DATA, "arcode-auto-rotate.log")
    os.makedirs(DATA, exist_ok=True)

    def logline(msg):
        line = time.strftime("%Y-%m-%d %H:%M:%S") + " " + msg
        print(line, flush=True)
        with open(log, "a") as f:
            f.write(line + "\n")

    logline("auto watch started, interval=%ds" % interval)
    while True:
        try:
            mode = open(MODE_FILE).read().strip() if os.path.isfile(MODE_FILE) else "tor"
            proxy = "http://127.0.0.1:18082" if mode == "warp" else "http://127.0.0.1:18081"
            ip = trace_ip(proxy)
            res = test_usage(proxy)
            if res is True:
                logline("OK mode=%s exit=%s" % (mode, ip))
            else:
                logline("LIMITED mode=%s exit=%s probe=%s -> trigger reset" %
                        (mode, ip, res))
                new_mode, new_ip = do_reset(verbose=False)
                if new_mode:
                    logline("RECOVERED mode=%s exit=%s" % (new_mode, new_ip))
                else:
                    logline("BLOCKED: upstream free pool limited on all exits, retry in %ds" % interval)
        except Exception as e:
            logline("watch error: %s" % e)
        time.sleep(interval)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "reset"
    proxy = "http://127.0.0.1:18082"

    if cmd == "clear-auth":
        clear_auth()
        wipe_db()
        rotate_fingerprint()
        return

    if cmd == "probe":
        ip = trace_ip(proxy)
        print("exit:", ip)
        print("confirm:", confirm_usage(proxy))
        return

    if cmd == "rotate":
        ip, err = warp_rotate()
        print("new exit:", ip, "err:", err)
        if ip:
            print("confirm:", confirm_usage(proxy))
        return

    if cmd == "tor":
        for attempt in range(1, 5):
            ip, err = tor_newnym()
            print("tor attempt %d: %s %s" % (attempt, ip, err or ""))
            if not ip:
                continue
            res = confirm_usage("http://127.0.0.1:18081")
            print("confirm:", res)
            if res is True:
                with open(MODE_FILE, "w") as f:
                    f.write("tor\n")
                print("OK: free usage works via Tor", ip)
                return
            time.sleep(3)
        print("BLOCKED on Tor")
        return

    if cmd == "auto":
        interval = int(sys.argv[2]) if len(sys.argv) > 2 else 300
        auto_loop(interval)
        return

    if cmd == "reset":
        do_reset(verbose=True)
        return


if __name__ == "__main__":
    main()
