"""Stable work partitions shared by melody and glyph training, with no ML runtime dependency."""
import hashlib
import json


def digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def real_split(group: str) -> str:
    """Assign entire works to permanent partitions, independent of order or sample count."""
    bucket = int(digest(group)[:8], 16) % 100
    if bucket < 10:
        return "test"
    return "val" if bucket < 25 else "train"


class Families:
    """Join work groups sharing a page or identical decoded crop."""

    def __init__(self):
        self.parents = {}
        self.seen = {}

    def root(self, group):
        self.parents.setdefault(group, group)
        while group != self.parents[group]:
            self.parents[group] = self.parents[self.parents[group]]
            group = self.parents[group]
        return group

    def link(self, group, signature):
        left = self.root(group)
        right = self.root(self.seen.setdefault(signature, group))
        self.parents[max(left, right)] = min(left, right)


def family_aliases(data_dir):
    """Known copies of one work or handwriting family share a caller-supplied identity."""
    path = data_dir / "feedback" / "families.json"
    aliases = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not isinstance(aliases, dict) or not all(isinstance(v, str) and v for v in aliases.values()):
        raise ValueError(f"{path} must map score IDs to nonempty family names")
    return aliases


def work_partitions(groups, assignments):
    """A discovered duplicate quarantines the connected family in its strictest partition."""
    assigned = {}
    priority = {"train": 0, "val": 1, "test": 2}
    for group, split in assignments:
        root = groups.root(group)
        if priority[split] > priority.get(assigned.get(root), -1):
            assigned[root] = split
    return assigned
