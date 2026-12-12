"""Read-only probe: what does an iPhone (an iPhone Duo in particular) report about its Home Screen?

It never writes to the phone. It asks SpringBoard for:
  - getIconState, format versions "2" (what Rejig uses) and "3"
  - getHomeScreenIconMetrics (may describe the icon grid)
  - getInterfaceOrientation
and saves the raw answers as property lists, plus a summary.json of their shape without app
names. Run it twice on an iPhone Duo, once closed and once open, then compare them.

USB only. Plug the phone in, unlock it, trust this Mac, and quit Rejig first (one client at a time):

    PY="$HOME/Library/Application Support/Rejig/.venv/bin/python3"
    "$PY" scripts/duo_probe.py closed      # phone folded, outer display on
    "$PY" scripts/duo_probe.py open        # phone unfolded, inner display on
    "$PY" scripts/duo_probe.py --compare duo-probe/closed duo-probe/open

The raw .plist files list your apps and folders; keep them to yourself. summary.json holds only
counts, keys and sizes, and is the file to share.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import plistlib
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

FORBIDDEN = ("set_icon_state", "reload_icon_state")
DEVICE_KEYS = ("ProductType", "ProductVersion", "BuildVersion", "HardwareModel", "DeviceClass")


def item_kind(item: Any) -> str:
    if not isinstance(item, dict):
        return type(item).__name__
    # Widgets and stacks also carry iconLists, so test for them before folders.
    if item.get("iconType") == "custom" or "gridSize" in item or "elementType" in item:
        return f"widget:{item.get('gridSize', '?')}"
    if "iconLists" in item:
        return "folder"
    if "webClipIdentifier" in item or "webClipURL" in item:
        return "webclip"
    if "bundleIdentifier" in item:
        return "app"
    return "other"


def item_keys(items: list[Any]) -> list[str]:
    return sorted({k for item in items if isinstance(item, dict) for k in item})


def shape(state: Any) -> dict[str, Any]:
    """Structure without names: section counts, item kinds and every key seen."""
    out: dict[str, Any] = {"type": type(state).__name__}
    if isinstance(state, list):
        sections = state
        out["sections"] = len(sections)
        out["note"] = "list form: [0] is expected to be the dock, [1:] the pages"
    elif isinstance(state, dict):
        out["top_level_keys"] = sorted(state)
        sections = []
        for key, value in state.items():
            if isinstance(value, list) and value and all(isinstance(v, list) for v in value):
                out.setdefault("list_of_pages_keys", {})[key] = len(value)
                sections.extend(value)
            elif isinstance(value, list):
                out.setdefault("flat_list_keys", {})[key] = len(value)
                sections.append(value)
            else:
                out.setdefault("other_keys", {})[key] = type(value).__name__
    else:
        return out
    summaries = []
    for section in sections:
        if not isinstance(section, list):
            summaries.append({"type": type(section).__name__})
            continue
        summaries.append({
            "items": len(section),
            "kinds": dict(Counter(item_kind(i) for i in section)),
            "item_keys": item_keys(section),
        })
    out["section_summaries"] = summaries
    return out


def plain(value: Any) -> Any:
    """JSON-safe copy (bytes and dates become descriptions)."""
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [plain(v) for v in value]
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    if isinstance(value, datetime):
        return value.isoformat()
    return value


async def probe(label: str, root: Path) -> Path:
    from pymobiledevice3.lockdown import create_using_usbmux
    from pymobiledevice3.services.springboard import SpringBoardServicesService

    target = root / label
    target.mkdir(parents=True, exist_ok=True)
    lockdown = await create_using_usbmux(connection_type="USB")
    summary: dict[str, Any] = {"label": label, "taken_at": datetime.now(UTC).isoformat()}
    try:
        values = getattr(lockdown, "all_values", None) or {}
        summary["device"] = {k: values.get(k) for k in DEVICE_KEYS}

        async def ask(name: str, call) -> Any:
            service = SpringBoardServicesService(lockdown=lockdown)
            for forbidden in FORBIDDEN:  # this script must never be able to write
                setattr(service, forbidden, None)
            try:
                await service.connect()
                return await asyncio.wait_for(call(service), timeout=30)
            except Exception as exc:  # record and carry on: each answer is useful alone
                summary.setdefault("errors", {})[name] = f"{type(exc).__name__}: {exc}"
                return None
            finally:
                try:
                    await service.close()
                except Exception:
                    pass

        for version in ("2", "3"):
            state = await ask(f"icon_state_v{version}", lambda s, v=version: s.get_icon_state(format_version=v))
            if state is not None:
                (target / f"icon_state_v{version}.plist").write_bytes(plistlib.dumps(state, fmt=plistlib.FMT_BINARY))
                summary[f"icon_state_v{version}"] = shape(state)

        metrics = await ask("icon_metrics", lambda s: s.get_homescreen_icon_metrics())
        if metrics is not None:
            (target / "icon_metrics.plist").write_bytes(plistlib.dumps(metrics, fmt=plistlib.FMT_BINARY))
            summary["icon_metrics"] = plain(metrics)  # numbers only, no app names

        orientation = await ask("orientation", lambda s: s.get_interface_orientation())
        if orientation is not None:
            summary["orientation"] = getattr(orientation, "name", str(orientation))
    finally:
        try:
            await lockdown.close()
        except Exception:
            pass
    path = target / "summary.json"
    path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    return path


def compare(a: Path, b: Path) -> None:
    left = json.loads((a / "summary.json").read_text())
    right = json.loads((b / "summary.json").read_text())

    def walk(x: Any, y: Any, where: str) -> None:
        if isinstance(x, dict) and isinstance(y, dict):
            for key in sorted(set(x) | set(y)):
                if key == "taken_at" or key == "label":
                    continue
                walk(x.get(key), y.get(key), f"{where}.{key}" if where else key)
        elif x != y:
            print(f"{where}:\n  {a.name}: {json.dumps(x)}\n  {b.name}: {json.dumps(y)}")

    walk(left, right, "")
    print("(no other differences)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("label", nargs="?", help="a name for this reading, such as closed or open")
    parser.add_argument("--out", type=Path, default=Path("duo-probe"), help="folder for results (default ./duo-probe)")
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("DIR_A", "DIR_B"))
    args = parser.parse_args()
    if args.compare:
        compare(*args.compare)
        return 0
    if not args.label:
        parser.error("give a label (closed or open), or --compare DIR_A DIR_B")
    path = asyncio.run(probe(args.label, args.out))
    print(f"Saved {path.parent}. Share {path} only; the .plist files list your apps.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
