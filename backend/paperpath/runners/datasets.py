"""Datasets for level-3 exercises (PLAN §8.5, docs/phases/M5.md §1.6).

A dataset is downloaded once into `~/.paperpath/datasets/<name>/<version>/` by its adapter, inside the
exercise's own Python env (torchvision, `datasets`): PaperPath itself never imports torch. A subset is an
index file (`subsets/<key>.json`: the chosen sample indices), never a copy. Training code reads it through
`paperpath_data.load(split)`, which imports the `paperpath_adapters` module written into the run dir.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

MB = 1_000_000


@dataclass(frozen=True)
class Entry:
    name: str
    adapter: str  # torchvision | hf_datasets | url_archive | user_folder | synthetic
    ident: str  # torchvision class, HF id, URL, or "" for user folders
    version: str
    task: str  # classification | detection
    samples: dict[str, int]
    classes: list[str]
    size_bytes: int  # the full download
    licence: str = ""
    gated: bool = False  # registration or terms: Attach folder instead of Download
    dev_only: bool = False
    aliases: tuple[str, ...] = field(default_factory=tuple)

    def public(self) -> dict[str, Any]:
        d = asdict(self)
        d["aliases"] = list(self.aliases)
        return d


_CIFAR10 = ["airplane", "automobile", "bird", "cat", "deer", "dog", "frog", "horse", "ship", "truck"]
_VOC = ["aeroplane", "bicycle", "bird", "boat", "bottle", "bus", "car", "cat", "chair", "cow", "diningtable", "dog",
        "horse", "motorbike", "person", "pottedplant", "sheep", "sofa", "train", "tvmonitor"]  # fmt: skip

CATALOG: dict[str, Entry] = {
    e.name: e
    for e in [
        Entry(
            "MNIST",
            "torchvision",
            "MNIST",
            "1",
            "classification",
            {"train": 60000, "test": 10000},
            [str(i) for i in range(10)],
            12 * MB,
            "Creative Commons Attribution-Share Alike 3.0",
            aliases=("mnist",),
        ),
        Entry(
            "FashionMNIST",
            "torchvision",
            "FashionMNIST",
            "1",
            "classification",
            {"train": 60000, "test": 10000},
            [
                "T-shirt/top",
                "Trouser",
                "Pullover",
                "Dress",
                "Coat",
                "Sandal",
                "Shirt",
                "Sneaker",
                "Bag",
                "Ankle boot",
            ],
            31 * MB,
            "MIT",
            aliases=("fashion-mnist", "fashion mnist"),
        ),
        Entry(
            "CIFAR-10",
            "torchvision",
            "CIFAR10",
            "1",
            "classification",
            {"train": 50000, "test": 10000},
            _CIFAR10,
            170 * MB,
            "No licence stated; for research",
            aliases=("cifar10", "cifar 10"),
        ),
        Entry(
            "CIFAR-100",
            "torchvision",
            "CIFAR100",
            "1",
            "classification",
            {"train": 50000, "test": 10000},
            [f"class {i}" for i in range(100)],
            169 * MB,
            "No licence stated; for research",
            aliases=("cifar100",),
        ),
        Entry(
            "VOC 2007",
            "torchvision",
            "VOCDetection:2007",
            "2007",
            "detection",
            {"train": 2501, "val": 2510},
            _VOC,
            460 * MB,
            "Flickr terms; for research",
            aliases=("voc2007", "pascal voc 2007", "voc 07"),
        ),
        Entry(
            "VOC 2012",
            "torchvision",
            "VOCDetection:2012",
            "2012",
            "detection",
            {"train": 5717, "val": 5823},
            _VOC,
            2000 * MB,
            "Flickr terms; for research",
            aliases=("voc2012", "pascal voc 2012", "voc 12"),
        ),
        Entry(
            "ImageNet",
            "user_folder",
            "",
            "ILSVRC2012",
            "classification",
            {"train": 1281167, "val": 50000},
            [],
            150_000 * MB,
            "Registration and the ImageNet terms of access are required: download it yourself from "
            "image-net.org and attach the folder.",
            gated=True,
            aliases=("ilsvrc", "imagenet-1k", "ilsvrc2012"),
        ),
        Entry(
            "COCO 2017",
            "user_folder",
            "",
            "2017",
            "detection",
            {"train": 118287, "val": 5000},
            [],
            19_000 * MB,
            "Annotations CC BY 4.0; images under Flickr terms. Too large to download here: attach a folder "
            "with train2017/ val2017/ and annotations/.",
            gated=True,
            aliases=("coco", "ms coco", "mscoco"),
        ),
        Entry(
            "Two blobs (synthetic)",
            "synthetic",
            "blobs",
            "1",
            "classification",
            {"train": 2000, "test": 500},
            ["left", "right"],
            0,
            "Generated locally (dev and tests)",
            dev_only=True,
            aliases=("synthetic",),
        ),
    ]
}


def find(name: str) -> Entry | None:
    n = name.strip().lower()
    for e in CATALOG.values():
        if n == e.name.lower() or n in e.aliases:
            return e
    return None


def dataset_root(home: Path, e: Entry) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "-", e.name.lower()).strip("-")
    return home / "datasets" / slug / re.sub(r"[^A-Za-z0-9.]+", "-", e.version)


@dataclass(frozen=True)
class SubsetParams:
    split: str = "train"
    n: int = 500
    classes: tuple[str, ...] = ()
    seed: int = 0

    def key(self) -> str:
        blob = json.dumps([self.split, self.n, sorted(self.classes), self.seed])
        return hashlib.sha256(blob.encode()).hexdigest()[:12]


def clamp(e: Entry, p: SubsetParams) -> SubsetParams:
    if p.split not in e.samples:
        raise ValueError(f"{e.name} has no “{p.split}” split (it has {', '.join(e.samples)}).")
    unknown = [c for c in p.classes if c not in e.classes]
    if unknown and e.classes:
        raise ValueError(f"{e.name} has no class {unknown[0]!r}.")
    n = max(1, min(int(p.n), e.samples[p.split]))
    return SubsetParams(p.split, n, tuple(sorted(p.classes)), int(p.seed))


def estimate(e: Entry, p: SubsetParams) -> dict[str, Any]:
    """What the picker shows: the one-off download and how much of it the subset uses."""
    total = e.samples.get(p.split, 1) or 1
    frac = min(1.0, p.n / total)
    if p.classes and e.classes:
        frac = min(frac, len(p.classes) / len(e.classes))
    return {
        "download_bytes": 0 if e.gated else e.size_bytes,
        "subset_bytes": int(e.size_bytes * frac),
        "fraction": round(frac, 4),
        "note": (
            "Attach a folder you've downloaded yourself."
            if e.gated
            else "Nothing to download: generated on your machine."
            if e.adapter == "synthetic"
            else f"Downloads the whole {e.name} once; the subset is an index into it, not a copy."
        ),
    }


def run_spec(e: Entry, root: Path, index_path: Path, p: SubsetParams) -> dict[str, Any]:
    """The PP_DATASET file a run reads (no database access from exercise code)."""
    return {
        "name": e.name, "adapter": e.adapter, "ident": e.ident, "task": e.task, "root": str(root),
        "index": str(index_path), "split": p.split, "classes": list(p.classes), "all_classes": e.classes,
        "seed": p.seed, "n": p.n,
    }  # fmt: skip


# Written into every run dir as paperpath_adapters.py; runs in the exercise env (numpy always there,
# torch/torchvision/datasets only when the exercise asked for them).
ADAPTERS_SOURCE = r'''
"""PaperPath dataset adapters (generated; runs inside the exercise env)."""
import json, os


def _rng(seed):
    import numpy as np
    return np.random.default_rng(seed)


def _blobs(spec, split):
    import numpy as np
    n_all = {"train": 2000, "test": 500}[split]
    r = np.random.default_rng(1234 if split == "train" else 4321)
    y = (np.arange(n_all) % 2).astype(float)
    x = r.normal(0, 1, size=(n_all, 2)) + np.where(y[:, None] > 0, 1.5, -1.5)
    return x, y


def _labels(spec, split):
    a, ident = spec["adapter"], spec["ident"]
    if a == "synthetic":
        return list(_blobs(spec, split)[1].astype(int))
    if a == "torchvision":
        ds = _torchvision(spec, split, download=False)
        t = getattr(ds, "targets", None)
        if t is not None:
            return [int(v) for v in t]
        return [0] * len(ds)   # detection sets: no single label, classes filter by annotation at load time
    if a == "hf_datasets":
        ds = _hf(spec, split)
        col = "label" if "label" in ds.column_names else ds.column_names[-1]
        return list(ds[col])
    if a == "user_folder":
        return [lbl for _p, lbl in _folder(spec, split)]
    return []


def make_index(spec, split, n, classes, seed):
    """Deterministic: the same spec, split, n, classes and seed give the same indices."""
    labels = _labels(spec, split)
    idx = list(range(len(labels)))
    if classes and spec.get("all_classes"):
        want = {spec["all_classes"].index(c) for c in classes if c in spec["all_classes"]}
        idx = [i for i in idx if labels[i] in want]
    order = _rng(seed).permutation(len(idx))
    return sorted(int(idx[i]) for i in order[: min(n, len(idx))])


def _torchvision(spec, split, download):
    import torchvision
    from torchvision import transforms as T
    name, _, year = spec["ident"].partition(":")
    cls = getattr(torchvision.datasets, name)
    root = spec["root"]
    if name.startswith("VOC"):
        return cls(root, year=year, image_set="train" if split == "train" else "val", download=download)
    return cls(root, train=(split == "train"), download=download, transform=T.ToTensor())


def _hf(spec, split):
    import datasets
    return datasets.load_dataset(spec["ident"], split=split, cache_dir=spec["root"])


def _folder(spec, split):
    base = os.path.join(spec["root"], split)
    if not os.path.isdir(base):
        base = spec["root"]
    classes = sorted(d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d)))
    out = []
    for ci, c in enumerate(classes):
        for f in sorted(os.listdir(os.path.join(base, c))):
            out.append((os.path.join(base, c, f), ci))
    return out


def download(spec):
    a = spec["adapter"]
    if a == "torchvision":
        for split in ("train", "test"):
            try:
                _torchvision(spec, split, download=True)
            except TypeError:
                pass
    elif a == "hf_datasets":
        _hf(spec, "train")
    elif a == "url_archive":
        import tarfile, urllib.request, zipfile
        os.makedirs(spec["root"], exist_ok=True)
        dest = os.path.join(spec["root"], "archive")
        urllib.request.urlretrieve(spec["ident"], dest)
        if zipfile.is_zipfile(dest):
            zipfile.ZipFile(dest).extractall(spec["root"])
        elif tarfile.is_tarfile(dest):
            tarfile.open(dest).extractall(spec["root"], filter="data")


def load(spec, split="train"):
    """numpy (x, y) for synthetic; a torch Subset for torchvision; a datasets.Dataset for HF; a list of
    (path, label) for folders. Always only the indices you picked for the subset's split."""
    idx = json.load(open(spec["index"]))["indices"] if split == spec["split"] else None
    a = spec["adapter"]
    if a == "synthetic":
        x, y = _blobs(spec, split)
        return (x[idx], y[idx]) if idx is not None else (x, y)
    if a == "torchvision":
        import torch.utils.data as tud
        ds = _torchvision(spec, split, download=False)
        return tud.Subset(ds, idx) if idx is not None else ds
    if a == "hf_datasets":
        ds = _hf(spec, split)
        return ds.select(idx) if idx is not None else ds
    items = _folder(spec, split)
    return [items[i] for i in idx] if idx is not None else items


if __name__ == "__main__":
    import sys
    cmd, spec_path = sys.argv[1], sys.argv[2]
    spec = json.load(open(spec_path))
    if cmd == "download":
        download(spec)
    elif cmd == "index":
        idx = make_index(spec, spec["split"], spec["n"], spec["classes"], spec["seed"])
        with open(spec["index"], "w") as f:
            json.dump({"indices": idx, "split": spec["split"], "seed": spec["seed"]}, f)
        print("indexed", len(idx), "samples")
'''
