"""Step 7: ordering — prerequisite DAG from citation edges (M0), spine between anchors, branches."""

from __future__ import annotations

import itertools
from collections.abc import Iterable
from dataclasses import dataclass, field

import networkx as nx

from paperpath.pathbuilder.pool import Pool
from paperpath.pathbuilder.topicspec import DEPTH_BUDGET, TopicSpec


@dataclass
class Ordered:
    spine: list[str]
    branches: dict[str, str]  # node → spine node it hangs off (latest spine prereq, or first dependent)
    stages: list[list[str]]  # spine segments
    dag: nx.DiGraph  # prereq → dependent, transitively reduced
    order: list[str] = field(
        default_factory=list
    )  # full reading order (spine with branches after their parent)
    removed_cycle_edges: list[tuple[str, str]] = field(default_factory=list)
    # per stage, what it is for (told to the pedagogy step) and, in a map, the family of approaches it
    # covers ("" for none): the path page offers to go deeper into it
    stage_hints: list[str] = field(default_factory=list)
    stage_approach: list[str] = field(default_factory=list)


STORY_ROLES = (
    "why it came: the problem, and what came before the method",
    "the method itself",
    "its shortcomings, and the papers that fixed them",
)


def map_spine(
    pool: Pool, dag: nx.DiGraph, spine: list[str], topo_rank: dict[str, int]
) -> tuple[list[str], int]:
    """A map's spine: first the foundations (spine papers that two or more other families build on), then
    each family's papers together. Prerequisites still come first; where nothing forces the order, the
    family whose next paper is oldest goes next. Returns the spine and how many foundations lead it.

    Without this the spine ran in time order and families that grew side by side alternated stage by
    stage (seen live: VLA part I, world-action part I, VLA part II, ...)."""
    on = set(spine)
    fam = pool.family.get
    before = {k: nx.ancestors(dag, k) & on for k in spine}

    def families_building_on(k: str) -> int:
        """Families with a spine paper that builds on k directly, not only through k's own family's later
        papers (family b building on family a's last paper doesn't make a's first paper a foundation)."""
        kin = {s for s in on if s != k and fam(s) is not None and fam(s) == fam(k)}
        direct = nx.descendants(dag.subgraph(set(dag) - kin), k) & on
        fams = {fam(d) for d in direct if fam(d) is not None}
        if nx.descendants(dag, k) & kin:
            fams.add(fam(k))
        return len(fams)

    shared = {k for k in spine if families_building_on(k) >= 2}
    shared |= {a for k in shared for a in before[k]}  # what the foundations build on comes first too
    found = sorted(shared, key=lambda k: topo_rank[k])
    found = found[: max(1, len(spine) // 2)] if len(found) < len(spine) else []  # a topological prefix
    placed, out, cur = set(found), list(found), None
    rest = sorted((k for k in spine if k not in placed), key=lambda k: topo_rank[k])
    while rest:
        ready = [k for k in rest if before[k] <= placed]
        same = [k for k in ready if cur is not None and fam(k) in (cur, None)]
        k = (same or ready)[0]
        cur = fam(k) if fam(k) is not None else cur
        out.append(k)
        placed.add(k)
        rest.remove(k)
    return out, len(found)


def shape_stages(
    pool: Pool, spec: TopicSpec, spine: list[str], anchors: set[str], foundations: int = 0
) -> tuple[list[list[str]], list[str], list[str]]:
    """Cut the spine into stages (always contiguous, so reading order and prerequisites are untouched).
    A story: before the method · the method · after it. A map: a new stage where the spine moves to
    another family of approaches, at most one stage per family plus one; the first `foundations` papers
    (shared groundwork, see map_spine) are a stage of their own, named for no family. Otherwise (paths built before
    shapes): a new stage at each anchor."""
    if spec.shape == "story" and pool.focus in spine:
        i = spine.index(pool.focus)
        parts = [
            (spine[:i], STORY_ROLES[0]),
            ([pool.focus], STORY_ROLES[1]),
            (spine[i + 1 :], STORY_ROLES[2]),
        ]
        kept = [(s, h) for s, h in parts if s]
        return [s for s, _ in kept], [h for _, h in kept], ["" for _ in kept]
    if spec.shape == "map" and pool.family:
        labels: list[int | None] = []
        for k in spine[foundations:]:
            labels.append(pool.family.get(k, labels[-1] if labels else None))
        segs: list[list[str]] = [spine[:foundations]] if foundations else []
        seg_label: list[int | None] = [-1] if foundations else []  # -1: the foundations
        for k, lab in zip(spine[foundations:], labels, strict=True):
            if not segs or lab != seg_label[-1]:
                segs.append([])
                seg_label.append(lab)
            segs[-1].append(k)
        cap = max(2, min(len(spec.subtopics) + 1, 6))
        first = 1 if foundations else 0  # the foundations stage is never merged with a family
        while len(segs) - first > max(1, cap - first):  # merge the smallest stage into its smaller neighbour
            j = min(range(first, len(segs)), key=lambda x: (len(segs[x]), x))
            n = j - 1 if j == len(segs) - 1 or (j > first and len(segs[j - 1]) <= len(segs[j + 1])) else j + 1
            lo, hi = sorted((j, n))
            keep = lo if len(segs[lo]) >= len(segs[hi]) else hi
            segs[lo : hi + 1] = [segs[lo] + segs[hi]]
            seg_label[lo : hi + 1] = [seg_label[keep]]
        approach = []
        for i, s in enumerate(segs):  # the family most of the stage's papers belong to
            if foundations and i == 0:
                approach.append("")  # shared groundwork: no family, so nothing to go deeper into
                continue
            fams = [pool.family[k] for k in s if k in pool.family]
            top = max(set(fams), key=fams.count) if fams else None
            approach.append(spec.subtopics[top] if top is not None and top < len(spec.subtopics) else "")
        hints = [f"one family of approaches: {a}" if a else "" for a in approach]
        if foundations:
            hints[0] = "the foundations: what the families of approaches below all build on"
        return segs, hints, approach
    stages: list[list[str]] = []
    for k in spine:
        if not stages or (k in anchors and stages[-1]):
            stages.append([])
        stages[-1].append(k)
    return stages, ["" for _ in stages], ["" for _ in stages]


def _year(pool: Pool, k: str) -> int:
    return pool.cands[k].rec.year or 0


def prereq_dag(
    pool: Pool, nodes: list[str], extra: Iterable[tuple[str, str]] = ()
) -> tuple[nx.DiGraph, list[tuple[str, str]]]:
    """Prerequisite → dependent. Citations give the edges; `extra` adds (prereq, dependent) pairs from
    the concept map (a paper that uses a concept comes after the paper that introduces it)."""
    s = set(nodes)
    g = nx.DiGraph()
    g.add_nodes_from(nodes)
    for citing, cited in pool.graph.edges:
        if citing in s and cited in s:
            g.add_edge(cited, citing)  # read the cited paper first
    for pre, dep in extra:
        if pre in s and dep in s and pre != dep:
            g.add_edge(pre, dep)
    removed = []
    while True:
        try:
            cyc = nx.find_cycle(g)
        except nx.NetworkXNoCycle:
            break
        # break by year: drop the edge whose prerequisite is the newest
        u, v = max(((u, v) for u, v, *_ in cyc), key=lambda e: (_year(pool, e[0]), -_year(pool, e[1])))
        g.remove_edge(u, v)
        removed.append((u, v))
    red = nx.transitive_reduction(g)
    red.add_nodes_from(g.nodes)
    return red, removed


def _best_chain(g: nx.DiGraph, pool: Pool, src: str, dst: str, max_inner: int) -> list[str] | None:
    """Max total-score path src→dst with ≤ max_inner inner nodes (None if dst unreachable)."""
    if not nx.has_path(g, src, dst):
        return None
    between = (nx.descendants(g, src) & nx.ancestors(g, dst)) | {src, dst}
    sub = g.subgraph(between)
    topo = list(nx.topological_sort(sub))
    best: dict[tuple[str, int], tuple[float, list[str]]] = {(src, 0): (0.0, [src])}
    for u in topo:
        for n in range(max_inner + 1):
            if (u, n) not in best:
                continue
            sc, path = best[(u, n)]
            for v in sub.successors(u):
                nn = n + (0 if v == dst else 1)
                if nn > max_inner:
                    continue
                cand = (sc + pool.cands[v].score, [*path, v])
                if (v, nn) not in best or cand[0] > best[(v, nn)][0]:
                    best[(v, nn)] = cand
    ends = [best[(dst, n)] for n in range(max_inner + 1) if (dst, n) in best]
    return max(ends, key=lambda t: t[0])[1] if ends else None


def _home_by_family(
    pool: Pool,
    spec: TopicSpec,
    dag: nx.DiGraph,
    spine_idx: dict[str, int],
    stages: list[list[str]],
    approach: list[str],
    branches: dict[str, str],
    prelude: set[str],
    topo_rank: dict[str, int],
) -> None:
    """A map: a side paper joins the stage of its own family of approaches, when the reading order allows
    it (after every spine paper it builds on, before any it leads to). Otherwise it stays where it was:
    after the latest spine paper not newer than it, which put every recent side paper in the last stage."""
    for k in sorted(branches, key=lambda k: topo_rank[k]):
        if k in prelude:
            continue
        anc, desc = nx.ancestors(dag, k), nx.descendants(dag, k)
        lo = max(
            [spine_idx[s] for s in anc if s in spine_idx]
            + [spine_idx[branches[a]] for a in anc if a in branches],
            default=-1,
        )
        if spine_idx[branches[k]] < lo:  # something it builds on moved later: it can't come before that
            branches[k] = next(s for s, i in spine_idx.items() if i == lo)
        fam = pool.family.get(k)
        if fam is None or fam >= len(spec.subtopics):
            continue
        hi = min([spine_idx[s] for s in desc if s in spine_idx], default=len(spine_idx))
        fits = [
            s
            for i, st in enumerate(stages)
            if approach[i] == spec.subtopics[fam]
            for s in st
            if lo <= spine_idx[s] < hi
        ]
        if fits:
            branches[k] = fits[-1]


def order(pool: Pool, spec: TopicSpec, selected: list[str], extra: Iterable[tuple[str, str]] = ()) -> Ordered:
    spine_max, _ = DEPTH_BUDGET[spec.depth]
    extra = list(extra)  # used twice below
    dag, removed = prereq_dag(pool, selected, extra)
    yr = {k: _year(pool, k) for k in selected}
    off = {k for k in selected if k in pool.companions or pool.is_survey(k)}
    # the spine never runs through a survey. Its DAG is reduced without them: reducing first and dropping
    # them after would lose a direct edge that only looked redundant because a survey sat in between
    sdag = prereq_dag(pool, [k for k in selected if k not in off], extra)[0] if off else dag
    if not len(sdag):
        sdag = dag
    anchors = [a for a in pool.anchors if a in sdag]
    if not anchors:  # no landmarks: the best-scoring non-frontier paper anchors the spine
        anchors = [max(sdag, key=lambda k: pool.cands[k].score)]
    topo_rank = {
        k: i for i, k in enumerate(nx.lexicographical_topological_sort(dag, key=lambda k: (yr[k], k)))
    }
    anchors.sort(key=lambda k: topo_rank[k])
    inner_budget = max(0, spine_max - len(anchors))
    gaps = max(1, len(anchors) - 1)
    spine: list[str] = [anchors[0]]
    for a, b in itertools.pairwise(anchors):
        chain = _best_chain(sdag, pool, a, b, max(0, inner_budget // gaps)) or [a, b]
        spine.extend(chain[1:])
    # frontier tail: best-scoring descendant chain of the last anchor, using the remaining budget
    left = spine_max - len(spine)
    if left > 0:
        desc = [k for k in nx.descendants(sdag, spine[-1]) if k not in spine]
        tail: list[str] = []
        for k in sorted(desc, key=lambda k: topo_rank[k]):
            if len(tail) >= min(left, 3):
                break
            if not tail or nx.has_path(sdag, tail[-1], k):
                tail.append(k)
        spine.extend(tail)
    foundations = 0
    if spec.shape == "map" and pool.family:  # foundations first, then each family's papers together
        spine, foundations = map_spine(pool, dag, spine, topo_rank)
    spine_idx = {k: i for i, k in enumerate(spine)}
    branches: dict[str, str] = {}
    prelude: set[str] = set()
    # topo order so a branch's own non-spine prerequisites already have a parent
    for k in sorted((k for k in selected if k not in spine_idx), key=lambda k: topo_rank[k]):
        anc = nx.ancestors(dag, k)
        pre = [s for s in anc if s in spine_idx] + [branches[a] for a in anc if a in branches]
        if pre:
            branches[k] = max(pre, key=lambda s: spine_idx[s])
            continue
        later = [s for s in nx.descendants(dag, k) if s in spine_idx]
        if later:  # a prerequisite of the spine with nothing before it: prelude to its first dependent
            branches[k] = min(later, key=lambda s: spine_idx[s])
            prelude.add(k)
        else:  # unrelated by citation: hang it off the latest spine paper not newer than it
            older = [s for s in spine if yr[s] <= yr[k]]
            branches[k] = older[-1] if older else spine[0]
    stages, hints, approach = shape_stages(pool, spec, spine, set(anchors), foundations)
    if spec.shape == "map" and pool.family:
        _home_by_family(pool, spec, dag, spine_idx, stages, approach, branches, prelude, topo_rank)

    # Reading order: a topological sort (prerequisites always first), grouped by spine position:
    # prelude of spine[i] → spine[i] → branches of spine[i]. Three groups per spine paper, so a prelude of
    # spine[i] (3i-1) never shares a group with the branches of spine[i-1] (3i-2).
    def group(k: str) -> tuple[int, int]:
        if k in spine_idx:
            return (3 * spine_idx[k], 0)
        p = spine_idx[branches[k]]
        return (3 * p - 1, topo_rank[k]) if k in prelude else (3 * p + 1, topo_rank[k])

    full = list(nx.lexicographical_topological_sort(dag, key=lambda k: (*group(k), k)))
    return Ordered(spine, branches, stages, dag, full, removed, hints, approach)
