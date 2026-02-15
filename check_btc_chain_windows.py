#!/usr/bin/env python3
import os
import argparse
from pathlib import Path
import string

# Heurystyka: "pełny/prune node" vs tylko portfel
FULLNODE_MARKERS = [
    ("blocks dir",   lambda p: (p / "blocks").is_dir()),
    ("blk*.dat",     lambda p: any((p / "blocks").glob("blk*.dat"))),
    ("chainstate",   lambda p: (p / "chainstate").is_dir()),
]
EXTRA_MARKERS = [
    ("indexes",      lambda p: (p / "indexes").is_dir()),
    ("peers.dat",    lambda p: (p / "peers.dat").is_file()),
    ("wallet.dat",   lambda p: (p / "wallet.dat").is_file()),
]

SKIP_DIR_NAMES = {
    "$Recycle.Bin", "System Volume Information", "Windows", "Program Files",
    "Program Files (x86)", "ProgramData", "Recovery", "node_modules",
    ".git", ".cache", "Temp", "tmp"
}

def human_bytes(n: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    x = float(n)
    for u in units:
        if x < 1024:
            return f"{x:.2f} {u}"
        x /= 1024
    return f"{x:.2f} EB"

def safe_dir_size(path: Path, max_files: int = 2_000_000) -> int:
    total = 0
    count = 0
    stack = [path]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for e in it:
                    if count >= max_files:
                        return total
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir(follow_symlinks=False):
                            stack.append(Path(e.path))
                        elif e.is_file(follow_symlinks=False):
                            total += e.stat().st_size
                            count += 1
                    except (PermissionError, FileNotFoundError):
                        continue
        except (PermissionError, FileNotFoundError, NotADirectoryError):
            continue
    return total

def windows_bitcoin_candidates() -> list[Path]:
    cands = []
    appdata = os.environ.get("APPDATA")
    localappdata = os.environ.get("LOCALAPPDATA")
    userprofile = os.environ.get("USERPROFILE")

    if appdata:
        cands.append(Path(appdata) / "Bitcoin")  # standard Bitcoin Core
    if localappdata:
        cands.append(Path(localappdata) / "Bitcoin")
    if userprofile:
        # czasem ludzie kopiują/przenoszą ręcznie
        cands.append(Path(userprofile) / "Bitcoin")
        cands.append(Path(userprofile) / "Documents" / "Bitcoin")

    # dedupe
    seen = set()
    out = []
    for p in cands:
        sp = str(p).lower()
        if sp not in seen:
            out.append(p)
            seen.add(sp)
    return out

def analyze_dir(root: Path) -> dict | None:
    if not root.exists() or not root.is_dir():
        return None

    hits_full = []
    for name, fn in FULLNODE_MARKERS:
        try:
            if fn(root):
                hits_full.append(name)
        except Exception:
            pass

    hits_extra = []
    for name, fn in EXTRA_MARKERS:
        try:
            if fn(root):
                hits_extra.append(name)
        except Exception:
            pass

    # Rozróżnienie:
    # - FULLNODE-like: ma blocks + blk*.dat + chainstate (zwykle)
    # - Wallet-only: może mieć wallet.dat bez blocks/chainstate
    if hits_full:
        # policz rozmiar najważniejszych katalogów
        size = 0
        for d in ["blocks", "chainstate", "indexes"]:
            p = root / d
            if p.exists():
                size += safe_dir_size(p)
        return {
            "kind": "FULLNODE/PRUNED-LIKE",
            "path": root,
            "full_hits": hits_full,
            "extra_hits": hits_extra,
            "approx_size": size,
        }

    if "wallet.dat" in hits_extra:
        return {
            "kind": "WALLET-ONLY (bez pełnego łańcucha w tym katalogu)",
            "path": root,
            "full_hits": [],
            "extra_hits": hits_extra,
            "approx_size": safe_dir_size(root),
        }

    return None

def list_drives() -> list[Path]:
    drives = []
    for letter in string.ascii_uppercase:
        p = Path(f"{letter}:\\")
        if p.exists():
            drives.append(p)
    return drives

def deep_scan(start: Path, max_depth: int = 6) -> list[dict]:
    start = start.resolve()
    results = []
    stack = [(start, 0)]

    while stack:
        cur, depth = stack.pop()

        # skip ciężkich/systemowych katalogów (po nazwie)
        if cur.name in SKIP_DIR_NAMES and depth > 0:
            continue

        info = analyze_dir(cur)
        if info:
            results.append(info)

        if depth >= max_depth:
            continue

        try:
            with os.scandir(cur) as it:
                for e in it:
                    try:
                        if e.is_symlink():
                            continue
                        if e.is_dir(follow_symlinks=False):
                            stack.append((Path(e.path), depth + 1))
                    except (PermissionError, FileNotFoundError):
                        continue
        except (PermissionError, FileNotFoundError, NotADirectoryError):
            continue

    # dedupe po ścieżce
    uniq = {}
    for r in results:
        uniq[str(r["path"]).lower()] = r
    return list(uniq.values())

def main():
    ap = argparse.ArgumentParser(
        description="Windows: sprawdza, czy na komputerze są lokalnie dane blockchaina Bitcoina (Bitcoin Core)."
    )
    ap.add_argument("--deep", action="store_true",
                    help="Skanuj wskazany katalog (wolniejsze).")
    ap.add_argument("--root", type=str, default=None,
                    help="Katalog startowy dla --deep (np. C:\\ lub C:\\Users\\TwojaNazwa).")
    ap.add_argument("--depth", type=int, default=6,
                    help="Maksymalna głębokość skanu dla --deep (domyślnie: 6).")
    ap.add_argument("--scan-all-drives", action="store_true",
                    help="Deep scan każdego dysku (C:, D:, ...). Uwaga: może trwać długo.")
    args = ap.parse_args()

    print("== Szybki test typowych lokalizacji Bitcoin Core na Windows ==")
    found = False
    for cand in windows_bitcoin_candidates():
        info = analyze_dir(cand)
        if info:
            found = True
            print(f"\n[ZNALEZIONO] {info['kind']}")
            print(f"  Ścieżka: {info['path']}")
            if info["full_hits"]:
                print(f"  Wskaźniki (łańcuch): {', '.join(info['full_hits'])}")
            if info["extra_hits"]:
                print(f"  Dodatkowe: {', '.join(info['extra_hits'])}")
            print(f"  Szac. rozmiar: {human_bytes(info['approx_size'])}")

    if not found:
        print("Nie znaleziono standardowego katalogu danych Bitcoin Core w typowych ścieżkach.")

    if args.scan_all_drives:
        print("\n== Deep scan: wszystkie dyski (uwaga: wolne) ==")
        all_res = []
        for d in list_drives():
            print(f"\nSkanuję: {d} (depth={args.depth}) ...")
            all_res.extend(deep_scan(d, max_depth=args.depth))
        if not all_res:
            print("\nDeep scan: nic nie znaleziono.")
        else:
            print(f"\nDeep scan: znaleziono {len(all_res)} potencjalnych lokalizacji:\n")
            for r in all_res:
                print(f"- {r['kind']} @ {r['path']}")
                if r["full_hits"]:
                    print(f"  Wskaźniki: {', '.join(r['full_hits'])}")
                if r["extra_hits"]:
                    print(f"  Dodatkowe: {', '.join(r['extra_hits'])}")
                print(f"  Szac. rozmiar: {human_bytes(r['approx_size'])}\n")

    elif args.deep:
        root = Path(args.root) if args.root else Path.home()
        print(f"\n== Deep scan: {root} (depth={args.depth}) ==")
        res = deep_scan(root, max_depth=args.depth)
        if not res:
            print("Deep scan: nic nie znaleziono w zadanym zakresie.")
        else:
            print(f"Deep scan: znaleziono {len(res)} potencjalnych lokalizacji:\n")
            for r in res:
                print(f"- {r['kind']} @ {r['path']}")
                if r["full_hits"]:
                    print(f"  Wskaźniki: {', '.join(r['full_hits'])}")
                if r["extra_hits"]:
                    print(f"  Dodatkowe: {', '.join(r['extra_hits'])}")
                print(f"  Szac. rozmiar: {human_bytes(r['approx_size'])}\n")

    print("\nTip: portfele SPV (np. Electrum) zwykle NIE przechowują całego łańcucha — co najwyżej nagłówki i dane portfela.")
    print("Jeśli chcesz, dopiszę wykrywanie popularnych portfeli (Electrum/Exodus itp.) oddzielnie.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
