"""Locate local score data independently of the installed ScoreLab version."""
import argparse
from contextlib import closing
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile


DATABASE = "scorelab.sqlite"
CHECKOUT = Path(__file__).resolve().parents[1]
# Inspect only familiar release names among neighboring directories. A custom installation
# can still be selected directly, without searching a user's filesystem.
RELEASE_NAME = re.compile(r"(?:scorelab(?:$|[ ._()\-\d].*)|release-v?\d[\w.\-]*)", re.I)


def user_locations():
    """Return the preference file and the database directory for a fresh installation."""
    home = Path.home()
    if sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local") / "ScoreLab"
        return root / "workspace.json", root / "data"
    if sys.platform == "darwin":
        root = home / "Library" / "Application Support" / "ScoreLab"
        return root / "workspace.json", root / "data"
    config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "scorelab"
    data = Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share") / "scorelab"
    return config / "workspace.json", data


@dataclass(frozen=True)
class Workspace:
    directory: Path
    source: str
    must_exist: bool = False
    remember: bool = False


def saved_directory(preference):
    try:
        raw = preference.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    try:
        value = json.loads(raw)["directory"]
        if not isinstance(value, str) or not Path(value).is_absolute():
            raise ValueError("Expected an absolute workspace directory")
        return Path(value)
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"Invalid ScoreLab workspace preference at {preference}. "
                         "Choose the correct library with python -m app.workspace use PATH.") from exc


def resolve_workspace(checkout=CHECKOUT):
    preference, default = user_locations()
    override = os.environ.get("SCORELAB_DATA")
    if override:
        # Keep support for intentional empty or new data directories supplied to the server.
        root = Path(override).expanduser().resolve()
        return Workspace(root, "SCORELAB_DATA")
    saved = saved_directory(preference)
    if saved is not None:
        return Workspace(saved, "Remembered workspace", must_exist=True)
    legacy = Path(checkout).resolve() / "data"
    if (legacy / DATABASE).is_file():
        return Workspace(legacy, "Existing installation data folder", must_exist=True, remember=True)
    return Workspace(default.resolve(), "Per-user data folder", remember=True)


def inspect_database(database):
    """Recognize the score-and-revision schema, including versions before library folders."""
    if not database.is_file():
        raise ValueError(f"No {DATABASE} found at {database}.")
    try:
        # 'ro' prevents a misspelt or unavailable source from creating an empty database.
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
            db.execute("SELECT id,title,revision FROM scores LIMIT 0")
            db.execute("SELECT score_id,rev,document FROM revisions LIMIT 0")
            return db.execute("SELECT count(*) FROM scores").fetchone()[0]
    except sqlite3.Error as exc:
        raise ValueError(f"Cannot read a ScoreLab score database at {database}: {exc}") from exc


def check_selected(workspace):
    if workspace.must_exist or (workspace.directory / DATABASE).exists():
        try:
            return inspect_database(workspace.directory / DATABASE)
        except ValueError as exc:
            raise ValueError(f"{exc} Restore the workspace or select its current location with "
                             "python -m app.workspace use PATH.") from exc
    return None


def remember_directory(directory, *, replace):
    """Publish a complete preference atomically. An automatic first run cannot replace a choice."""
    preference, _ = user_locations()
    preference.parent.mkdir(parents=True, exist_ok=True)
    pending = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=preference.parent,
                                         delete=False) as handle:
            pending = Path(handle.name)
            json.dump({"directory": str(directory.resolve())}, handle, ensure_ascii=False)
            handle.write("\n")
        if replace:
            os.replace(pending, preference)
        else:
            try:
                os.link(pending, preference)
            except FileExistsError:
                pass  # Another startup or an explicit selection already published the preference.
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def remember_after_start(workspace):
    if workspace.remember:
        try:
            remember_directory(workspace.directory, replace=False)
        except OSError as exc:
            # The existing database stays usable on read-only home/config filesystems.
            logging.getLogger(__name__).warning("Could not remember the ScoreLab workspace: %s. "
                                                "Set SCORELAB_DATA to %s for the next update.", exc, workspace.directory)


def installation_databases(path):
    """Support a data directory, an unpacked checkout, or a ZIP's outer release directory."""
    if path.name == DATABASE and path.is_file():
        return [path]
    return [path / DATABASE, path / "data" / DATABASE, path / "scorelab" / "data" / DATABASE]


def select_existing(raw_path):
    path = Path(raw_path).expanduser().resolve()
    found = {candidate.resolve() for candidate in installation_databases(path) if candidate.is_file()}
    if not found:
        raise ValueError(f"No {DATABASE} found at {path}. Select the old data directory or its database.")
    if len(found) > 1:
        raise ValueError("This directory contains several databases. Select one " + DATABASE + " file explicitly.")
    database = found.pop()
    count = inspect_database(database)
    remember_directory(database.parent, replace=True)
    return database, count


def list_nearby(search_root=None, checkout=CHECKOUT):
    # This is an explicit CLI diagnostic. Startup never searches siblings or selects one by score count.
    checkout = Path(checkout).resolve()
    preference, default = user_locations()
    candidates = set(installation_databases(checkout))
    candidates.add(default / DATABASE)
    saved = saved_directory(preference)
    if saved is not None:
        candidates.add(saved / DATABASE)
    if os.environ.get("SCORELAB_DATA"):
        candidates.add(Path(os.environ["SCORELAB_DATA"]).expanduser() / DATABASE)
    if search_root is not None:
        bases = [Path(search_root).expanduser().resolve()]
        if not bases[0].is_dir():
            raise ValueError(f"Choose an existing directory to inspect: {bases[0]}")
    else:
        bases = [checkout.parent]
        if checkout.name.lower() == "scorelab" and RELEASE_NAME.fullmatch(checkout.parent.name):
            bases.append(checkout.parent.parent)
    for base in bases:
        candidates.update(installation_databases(base))
        for child in base.iterdir():
            if RELEASE_NAME.fullmatch(child.name) and child.is_dir():
                candidates.update(installation_databases(child))
    result = []
    for path in sorted({p.resolve() for p in candidates if p.is_file()}):
        try:
            result.append((path, inspect_database(path)))
        except ValueError as exc:
            print(exc, file=sys.stderr)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("show", help="show the chosen database location")
    listing = commands.add_parser("list", help="list ScoreLab databases in nearby installation folders")
    listing.add_argument("--root", type=Path, help="directory containing the extracted ScoreLab releases")
    choose = commands.add_parser("use", help="remember an existing score library for the next server start")
    choose.add_argument("path", type=Path, help="old data folder, unpacked ScoreLab folder, or scorelab.sqlite")
    args = parser.parse_args(argv)
    try:
        if args.action == "list":
            matches = list_nearby(args.root)
            for path, count in matches:
                print(f"{count} score(s)  {path}")
            if not matches:
                print("No ScoreLab databases found in the locations checked. Try list --root PATH.")
        elif args.action == "use":
            path, count = select_existing(args.path)
            print(f"Remembered {path} ({count} scores). Restart the ScoreLab server.")
            if os.environ.get("SCORELAB_DATA"):
                print("SCORELAB_DATA is set. Clear it or point it at this data folder before restarting.")
        else:
            location = resolve_workspace()
            print(f"{location.source}: {location.directory / DATABASE}")
            count = check_selected(location)
            print("This workspace has not been initialized yet." if count is None else f"{count} score(s)")
    except (OSError, ValueError) as exc:
        parser.exit(1, str(exc) + "\n")


if __name__ == "__main__":
    main()
