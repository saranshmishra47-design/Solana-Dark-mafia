"""Files on disk: atomic JSON state, append-only CSV/JSONL, rotating log."""
import csv
import json
import logging
import logging.handlers
import os
import tempfile


class StateError(RuntimeError):
    pass


class Store:
    def __init__(self, data_dir):
        self.dir = data_dir
        os.makedirs(data_dir, exist_ok=True)

    def path(self, name):
        return os.path.join(self.dir, name)

    def load(self, name, default, critical=False):
        """Read a JSON file. A broken file is kept as .broken and the .bak copy is used.
        critical=True: if neither the file nor its .bak can be read, raise instead of
        starting empty (open positions must never be forgotten silently)."""
        p = self.path(name)
        if not os.path.exists(p) and not os.path.exists(p + ".bak"):
            return default
        for cand in (p, p + ".bak"):
            if not os.path.exists(cand):
                continue
            try:
                with open(cand, encoding="utf-8") as f:
                    return json.load(f)
            except (OSError, json.JSONDecodeError):
                if cand == p:
                    try:
                        os.replace(p, p + ".broken")
                    except OSError:
                        pass
        if critical:
            raise StateError(f"{name} and {name}.bak are both unreadable; fix or restore with "
                             f"`python run.py --restore BACKUP.zip` before starting")
        return default

    def save(self, name, obj):
        p = self.path(name)
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".tmp-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=1, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        if os.path.exists(p):
            try:
                os.replace(p, p + ".bak")       # previous good copy
            except OSError:
                pass
        os.replace(tmp, p)
        try:
            dfd = os.open(self.dir, os.O_RDONLY)
            os.fsync(dfd)
            os.close(dfd)
        except OSError:
            pass

    def append_csv(self, name, row: dict):
        p = self.path(name)
        new = not os.path.exists(p)
        with open(p, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(row.keys()))
            if new:
                w.writeheader()
            w.writerow(row)

    def read_csv(self, name):
        p = self.path(name)
        if not os.path.exists(p):
            return []
        with open(p, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))

    def append_jsonl(self, name, obj):
        with open(self.path(name), "a", encoding="utf-8") as f:
            f.write(json.dumps(obj, sort_keys=True) + "\n")

    def read_jsonl(self, name):
        p = self.path(name)
        if not os.path.exists(p):
            return []
        out = []
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass
        return out


def setup_logging(data_dir, verbose=False):
    os.makedirs(data_dir, exist_ok=True)
    log = logging.getLogger("copybot")
    log.setLevel(logging.DEBUG if verbose else logging.INFO)
    if not log.handlers:
        fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
        fh = logging.handlers.RotatingFileHandler(
            os.path.join(data_dir, "bot.log"), maxBytes=20_000_000, backupCount=3)
        fh.setFormatter(fmt)
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        log.addHandler(fh)
        log.addHandler(sh)
    return log
