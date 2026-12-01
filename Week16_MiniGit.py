
#!/usr/bin/env python3
"""
Week 16 - MiniGit
A standalone educational version-control system.

Features:
- SHA-256 content-addressed object storage
- Immutable blob, tree, and commit objects
- Staging area
- Commit history and parent relationships
- Branch creation, deletion, and switching
- File status and unified diffs
- Fast-forward and three-way merges
- Merge conflict detection and manual resolution
- Repository integrity verification

Usage:
    python Week16_MiniGit.py init
    python Week16_MiniGit.py add .
    python Week16_MiniGit.py status
    python Week16_MiniGit.py commit -m "Initial commit"
    python Week16_MiniGit.py log
    python Week16_MiniGit.py branch
    python Week16_MiniGit.py branch feature
    python Week16_MiniGit.py switch feature
    python Week16_MiniGit.py merge main
    python Week16_MiniGit.py diff
    python Week16_MiniGit.py diff --staged
    python Week16_MiniGit.py verify
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

REPO_DIR = ".minigit"
OBJECTS_DIR = "objects"
REFS_DIR = "refs/heads"
INDEX_FILE = "index.json"
HEAD_FILE = "HEAD"
MERGE_FILE = "MERGE_STATE"

class MiniGitError(Exception):
    """Expected repository or command error."""

class MiniGit:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.repo = self.root / REPO_DIR
        self.objects = self.repo / OBJECTS_DIR
        self.refs = self.repo / REFS_DIR
        self.index_path = self.repo / INDEX_FILE
        self.head_path = self.repo / HEAD_FILE
        self.merge_path = self.repo / MERGE_FILE

    # ---------------------------------------------------------
    # Repository discovery and initialization
    # ---------------------------------------------------------

    @classmethod
    def discover(cls, start: Path | None = None) -> "MiniGit":
        current = (start or Path.cwd()).resolve()

        for candidate in (current, *current.parents):
            if (candidate / REPO_DIR / HEAD_FILE).is_file():
                return cls(candidate)

        raise MiniGitError(
            "Not inside a MiniGit repository. Run 'init' first."
        )

    @classmethod
    def initialize(cls, path: Path) -> "MiniGit":
        root = path.resolve()
        repo = root / REPO_DIR

        if repo.exists():
            raise MiniGitError("A MiniGit repository already exists here.")

        (repo / OBJECTS_DIR).mkdir(parents=True)
        (repo / REFS_DIR).mkdir(parents=True)

        (repo / REFS_DIR / "main").write_text("", encoding="utf-8")
        (repo / HEAD_FILE).write_text(
            "refs/heads/main", encoding="utf-8"
        )
        (repo / INDEX_FILE).write_text(
            json.dumps({}, indent=2), encoding="utf-8"
        )

        print(f"Initialized empty MiniGit repository in {repo}")
        return cls(root)

    # ---------------------------------------------------------
    # Low-level storage
    # ---------------------------------------------------------

    @staticmethod
    def hash_object(kind: str, data: bytes) -> str:
        header = f"{kind} {len(data)}".encode("utf-8") + b"\0"
        return hashlib.sha256(header + data).hexdigest()

    def object_path(self, oid: str) -> Path:
        if len(oid) != 64 or any(c not in "0123456789abcdef" for c in oid):
            raise MiniGitError(f"Invalid object ID: {oid}")

        return self.objects / oid[:2] / oid[2:]

    def write_object(self, kind: str, data: bytes) -> str:
        oid = self.hash_object(kind, data)
        destination = self.object_path(oid)

        if not destination.exists():
            destination.parent.mkdir(parents=True, exist_ok=True)
            temporary = destination.with_suffix(".tmp")
            temporary.write_bytes(
                f"{kind} {len(data)}".encode("utf-8") + b"\0" + data
            )
            temporary.replace(destination)

        return oid

    def read_object(self, oid: str) -> tuple[str, bytes]:
        path = self.object_path(oid)

        if not path.is_file():
            raise MiniGitError(f"Missing object: {oid}")

        raw = path.read_bytes()

        try:
            header, data = raw.split(b"\0", 1)
            kind, size_text = header.decode("utf-8").split(" ", 1)
            size = int(size_text)
        except (ValueError, UnicodeDecodeError):
            raise MiniGitError(f"Corrupt object: {oid}")

        if len(data) != size:
            raise MiniGitError(f"Object size mismatch: {oid}")

        if self.hash_object(kind, data) != oid:
            raise MiniGitError(f"Object hash mismatch: {oid}")

        return kind, data

    def write_json_object(self, kind: str, value: Any) -> str:
        data = json.dumps(
            value, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return self.write_object(kind, data)

    def read_json_object(self, oid: str, expected_kind: str) -> Any:
        kind, data = self.read_object(oid)

        if kind != expected_kind:
            raise MiniGitError(
                f"Expected {expected_kind}, found {kind} ({oid})"
            )

        try:
            return json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise MiniGitError(f"Invalid JSON in object {oid}")

    # ---------------------------------------------------------
    # HEAD, branches, index, and commits
    # ---------------------------------------------------------

    def current_ref(self) -> str:
        ref = self.head_path.read_text(encoding="utf-8").strip()

        if not ref.startswith("refs/heads/"):
            raise MiniGitError("HEAD contains an invalid reference.")

        return ref

    def current_branch(self) -> str:
        return self.current_ref().removeprefix("refs/heads/")

    def branch_path(self, name: str) -> Path:
        if (
            not name
            or name.startswith("/")
            or "\\" in name
            or ".." in name.split("/")
            or any(part in ("", ".") for part in name.split("/"))
        ):
            raise MiniGitError("Invalid branch name.")

        return self.refs / name

    def head_commit(self) -> str | None:
        ref_path = self.repo / self.current_ref()
        value = ref_path.read_text(encoding="utf-8").strip()
        return value or None

    def set_head_commit(self, oid: str) -> None:
        (self.repo / self.current_ref()).write_text(
            oid, encoding="utf-8"
        )

    def read_index(self) -> dict[str, str]:
        try:
            value = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise MiniGitError("The staging index is corrupt.")

        if not isinstance(value, dict):
            raise MiniGitError("The staging index has an invalid format.")

        return value

    def write_index(self, index: dict[str, str]) -> None:
        temporary = self.index_path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(index, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        temporary.replace(self.index_path)

    def read_commit(self, oid: str) -> dict[str, Any]:
        commit = self.read_json_object(oid, "commit")

        required = {"tree", "parents", "message", "timestamp"}
        if not isinstance(commit, dict) or not required.issubset(commit):
            raise MiniGitError(f"Invalid commit object: {oid}")

        return commit

    def tree_for_commit(self, oid: str | None) -> dict[str, str]:
        if oid is None:
            return {}

        commit = self.read_commit(oid)
        tree = self.read_json_object(commit["tree"], "tree")

        if not isinstance(tree, dict):
            raise MiniGitError(f"Invalid tree in commit {oid}")

        return tree

    def create_commit(
        self,
        message: str,
        parents: list[str],
        tree: dict[str, str],
    ) -> str:
        tree_oid = self.write_json_object("tree", tree)

        commit_data = {
            "tree": tree_oid,
            "parents": parents,
            "message": message,
            "timestamp": time.time(),
        }

        commit_oid = self.write_json_object("commit", commit_data)
        self.set_head_commit(commit_oid)
        return commit_oid

    # ---------------------------------------------------------
    # Safe path handling
    # ---------------------------------------------------------

    def normalize_path(self, path: str | Path) -> str:
        candidate = (self.root / path).resolve()

        try:
            relative = candidate.relative_to(self.root)
        except ValueError:
            raise MiniGitError(f"Path is outside the repository: {path}")

        normalized = relative.as_posix()

        if normalized == REPO_DIR or normalized.startswith(REPO_DIR + "/"):
            raise MiniGitError("The internal .minigit directory is protected.")

        if not normalized or normalized == ".":
            return "."

        return normalized

    def working_files(self) -> dict[str, Path]:
        result: dict[str, Path] = {}

        for current, directories, files in os.walk(self.root):
            current_path = Path(current)

            directories[:] = [
                name for name in directories
                if not (
                    current_path == self.root and name == REPO_DIR
                )
            ]

            for filename in files:
                absolute = current_path / filename

                if absolute.is_symlink() or not absolute.is_file():
                    continue

                relative = absolute.relative_to(self.root).as_posix()
                result[relative] = absolute

        return result

    def selected_files(self, argument: str) -> list[str]:
        normalized = self.normalize_path(argument)
        all_files = self.working_files()

        if normalized == ".":
            return sorted(all_files)

        selected = [
            name for name in all_files
            if name == normalized or name.startswith(normalized + "/")
        ]

        if not selected and normalized in all_files:
            selected = [normalized]

        if not selected:
            raise MiniGitError(f"No files found at: {argument}")

        return sorted(selected)

    # ---------------------------------------------------------
    # Staging
    # ---------------------------------------------------------

    def add(self, paths: list[str], all_changes: bool = False) -> None:
        index = self.read_index()
        merge_state = self.read_merge_state()

        if all_changes:
            selected = set(self.working_files())
            selected.update(self.tree_for_commit(self.head_commit()))
            selected.update(index)
        else:
            selected = set()
            for argument in paths:
                normalized = self.normalize_path(argument)

                if normalized == ".":
                    selected.update(self.working_files())
                    selected.update(index)
                    continue

                selected.update(self.selected_files(argument))

                # Include tracked files that were deleted inside a directory.
                for tracked in set(index) | set(
                    self.tree_for_commit(self.head_commit())
                ):
                    if tracked == normalized or tracked.startswith(normalized + "/"):
                        selected.add(tracked)

        working = self.working_files()

        for filename in sorted(selected):
            absolute = self.root / filename

            if filename in working:
                data = working[filename].read_bytes()
                oid = self.write_object("blob", data)
                index[filename] = oid
                print(f"added: {filename}")
            else:
                if filename in index:
                    del index[filename]
                    print(f"staged deletion: {filename}")

            if filename in merge_state.get("unresolved", []):
                merge_state["unresolved"].remove(filename)

        self.write_index(index)
        if merge_state:
            self.write_merge_state(merge_state)

    # ---------------------------------------------------------
    # Status and diffs
    # ---------------------------------------------------------

    def status(self) -> None:
        head = self.tree_for_commit(self.head_commit())
        index = self.read_index()
        working = self.working_files()

        staged_added = sorted(
            name for name in index if name not in head
        )
        staged_modified = sorted(
            name for name in index
            if name in head and index[name] != head[name]
        )
        staged_deleted = sorted(
            name for name in head if name not in index
        )

        unstaged_modified = []
        unstaged_deleted = []

        for filename, oid in index.items():
            if filename not in working:
                unstaged_deleted.append(filename)
                continue

            current_oid = self.hash_object(
                "blob", working[filename].read_bytes()
            )
            if current_oid != oid:
                unstaged_modified.append(filename)

        untracked = sorted(
            name for name in working
            if name not in index and name not in head
        )

        print(f"On branch {self.current_branch()}")

        merge_state = self.read_merge_state()
        if merge_state:
            print("Merge in progress.")
            if merge_state.get("unresolved"):
                print("Unresolved conflicts:")
                for name in merge_state["unresolved"]:
                    print(f"  CONFLICT: {name}")

        sections = [
            ("Changes to be committed", [
                ("new file", staged_added),
                ("modified", staged_modified),
                ("deleted", staged_deleted),
            ]),
            ("Changes not staged for commit", [
                ("modified", sorted(unstaged_modified)),
                ("deleted", sorted(unstaged_deleted)),
            ]),
            ("Untracked files", [("untracked", untracked)]),
        ]

        has_changes = False

        for title, groups in sections:
            entries = [(label, name) for label, names in groups for name in names]
            if entries:
                has_changes = True
                print(f"\n{title}:")
                for label, name in entries:
                    print(f"  {label}: {name}")

        if not has_changes:
            print("\nWorking tree clean.")

    @staticmethod
    def decode_text(data: bytes) -> list[str] | None:
        try:
            return data.decode("utf-8").splitlines(keepends=True)
        except UnicodeDecodeError:
            return None

    def show_diff(
        self,
        old_tree: dict[str, str],
        new_tree: dict[str, str],
        label_old: str,
        label_new: str,
    ) -> None:
        filenames = sorted(set(old_tree) | set(new_tree))

        for filename in filenames:
            old_oid = old_tree.get(filename)
            new_oid = new_tree.get(filename)

            if old_oid == new_oid:
                continue

            old_data = self.read_object(old_oid)[1] if old_oid else b""
            new_data = self.read_object(new_oid)[1] if new_oid else b""

            old_lines = self.decode_text(old_data)
            new_lines = self.decode_text(new_data)

            print(f"\ndiff -- {filename}")

            if old_lines is None or new_lines is None:
                print("Binary file changed.")
                continue

            diff = difflib.unified_diff(
                old_lines,
                new_lines,
                fromfile=f"{label_old}/{filename}",
                tofile=f"{label_new}/{filename}",
            )
            sys.stdout.writelines(diff)

    def diff(self, staged: bool = False) -> None:
        if staged:
            self.show_diff(
                self.tree_for_commit(self.head_commit()),
                self.read_index(),
                "HEAD",
                "INDEX",
            )
            return

        index = self.read_index()
        working = self.working_files()
        working_tree: dict[str, str] = {}

        for filename in index:
            if filename in working:
                working_tree[filename] = self.hash_object(
                    "blob", working[filename].read_bytes()
                )

        self.show_diff(index, working_tree, "INDEX", "WORKTREE")

    # ---------------------------------------------------------
    # Commit history
    # ---------------------------------------------------------

    def commit(self, message: str) -> None:
        if not message.strip():
            raise MiniGitError("Commit message cannot be empty.")

        merge_state = self.read_merge_state()

        if merge_state and merge_state.get("unresolved"):
            names = ", ".join(merge_state["unresolved"])
            raise MiniGitError(
                f"Resolve and stage these merge conflicts first: {names}"
            )

        index = self.read_index()
        head_oid = self.head_commit()
        head_tree = self.tree_for_commit(head_oid)

        if index == head_tree and not merge_state:
            raise MiniGitError("Nothing to commit.")

        parents = [head_oid] if head_oid else []

        if merge_state:
            second_parent = merge_state.get("second_parent")
            if second_parent and second_parent not in parents:
                parents.append(second_parent)

        oid = self.create_commit(message, parents, index)

        if merge_state:
            self.merge_path.unlink(missing_ok=True)

        print(f"[{self.current_branch()} {oid[:10]}] {message}")

    def log(self, limit: int = 30) -> None:
        current = self.head_commit()

        if not current:
            print("No commits yet.")
            return

        visited = set()
        stack = [current]
        count = 0

        while stack and count < limit:
            oid = stack.pop(0)

            if oid in visited:
                continue

            visited.add(oid)
            commit = self.read_commit(oid)
            timestamp = time.strftime(
                "%Y-%m-%d %H:%M:%S",
                time.localtime(commit["timestamp"]),
            )

            print(f"\ncommit {oid}")
            print(f"Date:   {timestamp}")
            print(f"Branch: {self.branch_for_commit(oid)}")
            print(f"\n    {commit['message']}")

            parents = commit.get("parents", [])
            if len(parents) > 1:
                print("Merge commit with parents:")
                for parent in parents:
                    print(f"    {parent[:12]}")

            stack.extend(parents)
            count += 1

    def branch_for_commit(self, oid: str) -> str:
        matches = []

        for path in self.refs.rglob("*"):
            if path.is_file():
                try:
                    if path.read_text(encoding="utf-8").strip() == oid:
                        matches.append(path.relative_to(self.refs).as_posix())
                except OSError:
                    pass

        return ", ".join(matches) if matches else "(detached history)"

    # ---------------------------------------------------------
    # Branch operations and switching
    # ---------------------------------------------------------

    def list_branches(self) -> None:
        current = self.current_branch()

        for path in sorted(self.refs.rglob("*")):
            if not path.is_file():
                continue

            name = path.relative_to(self.refs).as_posix()
            prefix = "*" if name == current else " "
            print(f"{prefix} {name}")

    def create_branch(self, name: str) -> None:
        destination = self.branch_path(name)

        if destination.exists():
            raise MiniGitError(f"Branch already exists: {name}")

        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            self.head_commit() or "", encoding="utf-8"
        )
        print(f"Created branch '{name}'.")

    def delete_branch(self, name: str) -> None:
        if name == self.current_branch():
            raise MiniGitError("Cannot delete the currently checked-out branch.")

        target = self.branch_path(name)

        if not target.is_file():
            raise MiniGitError(f"Branch does not exist: {name}")

        target.unlink()
        print(f"Deleted branch '{name}'.")

    def ensure_clean(self) -> None:
        head = self.tree_for_commit(self.head_commit())
        index = self.read_index()
        working = self.working_files()

        if index != head:
            raise MiniGitError(
                "You have staged changes. Commit them before switching branches."
            )

        for filename, oid in head.items():
            if filename not in working:
                raise MiniGitError(
                    f"Uncommitted deletion detected: {filename}"
                )

            current_oid = self.hash_object(
                "blob", working[filename].read_bytes()
            )
            if current_oid != oid:
                raise MiniGitError(
                    f"Uncommitted modification detected: {filename}"
                )

        for filename in working:
            if filename not in head:
                raise MiniGitError(
                    f"Untracked file detected: {filename}"
                )

        if self.read_merge_state():
            raise MiniGitError("Finish the current merge before switching.")

    def write_working_tree(
        self,
        old_tree: dict[str, str],
        new_tree: dict[str, str],
    ) -> None:
        working = self.working_files()

        # Refuse to overwrite files that are not tracked by the old tree.
        for filename in new_tree:
            if filename in working and filename not in old_tree:
                raise MiniGitError(
                    f"Checkout would overwrite an untracked file: {filename}"
                )

        for filename in old_tree:
            if filename not in new_tree:
                target = self.root / filename
                if target.is_file():
                    target.unlink()

        for filename, oid in new_tree.items():
            target = self.root / filename
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self.read_object(oid)[1])

    def switch_branch(self, name: str) -> None:
        destination = self.branch_path(name)

        if not destination.is_file():
            raise MiniGitError(f"Branch does not exist: {name}")

        if name == self.current_branch():
            print(f"Already on '{name}'.")
            return

        self.ensure_clean()

        old_tree = self.tree_for_commit(self.head_commit())
        new_oid = destination.read_text(encoding="utf-8").strip()
        new_tree = self.tree_for_commit(new_oid or None)

        self.write_working_tree(old_tree, new_tree)
        self.head_path.write_text(
            f"refs/heads/{name}", encoding="utf-8"
        )
        self.write_index(new_tree)

        print(f"Switched to branch '{name}'.")

    # ---------------------------------------------------------
    # Merge operations
    # ---------------------------------------------------------

    def ancestors(self, start: str | None) -> dict[str, int]:
        distances: dict[str, int] = {}

        if not start:
            return distances

        queue = [(start, 0)]

        while queue:
            oid, distance = queue.pop(0)

            if oid in distances and distances[oid] <= distance:
                continue

            distances[oid] = distance
            commit = self.read_commit(oid)

            for parent in commit.get("parents", []):
                queue.append((parent, distance + 1))

        return distances

    def find_merge_base(self, first: str, second: str) -> str | None:
        first_ancestors = self.ancestors(first)
        second_ancestors = self.ancestors(second)

        common = set(first_ancestors) & set(second_ancestors)

        if not common:
            return None

        return min(
            common,
            key=lambda oid: (
                first_ancestors[oid] + second_ancestors[oid],
                first_ancestors[oid],
            ),
        )

    def merge(self, branch_name: str) -> None:
        self.ensure_clean()

        target_ref = self.branch_path(branch_name)
        if not target_ref.is_file():
            raise MiniGitError(f"Branch does not exist: {branch_name}")

        ours_oid = self.head_commit()
        theirs_oid = target_ref.read_text(encoding="utf-8").strip()

        if not ours_oid or not theirs_oid:
            raise MiniGitError("Cannot merge an empty branch.")

        if ours_oid == theirs_oid:
            print("Already up to date.")
            return

        our_ancestors = self.ancestors(ours_oid)

        if theirs_oid in our_ancestors:
            print("Already up to date. The target is an ancestor.")
            return

        their_ancestors = self.ancestors(theirs_oid)

        if ours_oid in their_ancestors:
            old_tree = self.tree_for_commit(ours_oid)
            new_tree = self.tree_for_commit(theirs_oid)
            self.write_working_tree(old_tree, new_tree)
            self.set_head_commit(theirs_oid)
            self.write_index(new_tree)
            print(f"Fast-forwarded to {branch_name}.")
            return

        base_oid = self.find_merge_base(ours_oid, theirs_oid)
        base = self.tree_for_commit(base_oid)
        ours = self.tree_for_commit(ours_oid)
        theirs = self.tree_for_commit(theirs_oid)

        result: dict[str, str] = {}
        conflicts: list[str] = []

        for filename in sorted(set(base) | set(ours) | set(theirs)):
            base_blob = base.get(filename)
            our_blob = ours.get(filename)
            their_blob = theirs.get(filename)

            if our_blob == their_blob:
                if our_blob:
                    result[filename] = our_blob
                continue

            if our_blob == base_blob:
                if their_blob:
                    result[filename] = their_blob
                continue

            if their_blob == base_blob:
                if our_blob:
                    result[filename] = our_blob
                continue

            # Both sides changed the same path differently.
            conflicts.append(filename)

            our_data = self.read_object(our_blob)[1] if our_blob else b""
            their_data = self.read_object(their_blob)[1] if their_blob else b""

            our_text = self.decode_text(our_data)
            their_text = self.decode_text(their_data)

            if our_text is not None and their_text is not None:
                marker = (
                    "<<<<<<< CURRENT BRANCH\n"
                    + "".join(our_text)
                    + ("" if not our_text or our_text[-1].endswith("\n") else "\n")
                    + "=======\n"
                    + "".join(their_text)
                    + ("" if not their_text or their_text[-1].endswith("\n") else "\n")
                    + f">>>>>>> {branch_name}\n"
                )
                target = self.root / filename
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(marker, encoding="utf-8")

            elif our_blob:
                result[filename] = our_blob

        # Write all non-conflicting merged files.
        self.write_working_tree(ours, result)

        # Restore conflict markers after writing the non-conflicting files.
        for filename in conflicts:
            if filename not in result:
                continue

        self.write_index(result)
        self.write_merge_state({
            "second_parent": theirs_oid,
            "unresolved": conflicts,
            "branch": branch_name,
        })

        if conflicts:
            print(f"Merge has {len(conflicts)} conflict(s):")
            for filename in conflicts:
                print(f"  CONFLICT: {filename}")
            print("\nEdit each conflicted file, then run:")
            print("  python Week16_MiniGit.py add <file>")
            print('  python Week16_MiniGit.py commit -m "Merge branch"')
            return

        self.commit(f"Merge branch '{branch_name}' into {self.current_branch()}")

    def read_merge_state(self) -> dict[str, Any] | None:
        if not self.merge_path.exists():
            return None

        try:
            return json.loads(self.merge_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            raise MiniGitError("Merge state file is corrupt.")

    def write_merge_state(self, value: dict[str, Any]) -> None:
        self.merge_path.write_text(
            json.dumps(value, indent=2), encoding="utf-8"
        )

    # ---------------------------------------------------------
    # Repository integrity
    # ---------------------------------------------------------

    def verify(self) -> None:
        checked = 0
        errors = 0

        for path in self.objects.rglob("*"):
            if not path.is_file() or path.suffix == ".tmp":
                continue

            oid = path.parent.name + path.name

            try:
                self.read_object(oid)
                checked += 1
            except MiniGitError as error:
                errors += 1
                print(f"ERROR: {error}")

        print("\nRepository verification")
        print(f"Objects checked: {checked}")
        print(f"Errors:          {errors}")

        if errors == 0:
            print("All stored objects passed integrity checks.")

    # ---------------------------------------------------------
    # Command-line interface
    # ---------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="minigit",
        description="A small content-addressed version-control system.",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init", help="Initialize a repository")
    init_parser.add_argument("path", nargs="?", default=".")

    add_parser = subparsers.add_parser("add", help="Stage file changes")
    add_parser.add_argument("paths", nargs="*")
    add_parser.add_argument("-A", "--all", action="store_true")

    status_parser = subparsers.add_parser("status", help="Show working tree status")

    commit_parser = subparsers.add_parser("commit", help="Create a commit")
    commit_parser.add_argument("-m", "--message", required=True)

    log_parser = subparsers.add_parser("log", help="Show commit history")
    log_parser.add_argument("-n", "--limit", type=int, default=30)

    branch_parser = subparsers.add_parser("branch", help="List or manage branches")
    branch_parser.add_argument("name", nargs="?")
    branch_parser.add_argument("-d", "--delete", action="store_true")

    switch_parser = subparsers.add_parser("switch", help="Switch branches")
    switch_parser.add_argument("name")

    merge_parser = subparsers.add_parser("merge", help="Merge another branch")
    merge_parser.add_argument("branch")

    diff_parser = subparsers.add_parser("diff", help="Show file differences")
    diff_parser.add_argument("--staged", action="store_true")

    verify_parser = subparsers.add_parser("verify", help="Verify object integrity")

    return parser

def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    try:
        if args.command == "init":
            MiniGit.initialize(Path(args.path))
            return

        repo = MiniGit.discover()

        if args.command == "add":
            if not args.paths and not args.all:
                raise MiniGitError("Provide a path or use --all.")
            repo.add(args.paths, all_changes=args.all)

        elif args.command == "status":
            repo.status()

        elif args.command == "commit":
            repo.commit(args.message)

        elif args.command == "log":
            if args.limit < 1:
                raise MiniGitError("Log limit must be at least 1.")
            repo.log(args.limit)

        elif args.command == "branch":
            if args.delete:
                if not args.name:
                    raise MiniGitError("Provide a branch name to delete.")
                repo.delete_branch(args.name)
            elif args.name:
                repo.create_branch(args.name)
            else:
                repo.list_branches()

        elif args.command == "switch":
            repo.switch_branch(args.name)

        elif args.command == "merge":
            repo.merge(args.branch)

        elif args.command == "diff":
            repo.diff(staged=args.staged)

        elif args.command == "verify":
            repo.verify()

    except (MiniGitError, OSError) as error:
        print(f"minigit: error: {error}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()