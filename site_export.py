"""Export the graph and results as one JSON file for the web explorer in docs/.

Usage:
    python build_graph.py openai-math out
    python similarity.py out results          # writes results/rel_similar_to.csv
    python fuzzy_rules.py out results         # writes results/fuzzy/scores.csv
    python site_export.py out results docs/data.json

The explorer (docs/index.html) reads only docs/data.json, so it runs on
GitHub Pages with no server.
"""
import csv
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

TOP_HUMAN_WORKS = 12     # most-cited human works shown as hubs in the front-page graph
SIM_PER_MANUSCRIPT = 8   # similar manuscripts kept per manuscript
REFS_PER_MANUSCRIPT = 40  # cited human works kept per manuscript (most cited in the text first)


def read(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def kg_layout(out: list[dict], papers_rows: list, top: list[int]) -> dict:
    """Fixed 2-D positions for the front-page knowledge graph.

    Nodes: current manuscripts that use, or are used by, another current
    manuscript inside a proof, plus the TOP_HUMAN_WORKS most-cited human works,
    each joined to the shown manuscripts that cite it. Each connected cluster
    is laid out on its own (spring layout, fixed seed) and the clusters are
    then packed in rows, largest first, so small clusters do not drift away.
    """
    import networkx as nx
    import numpy as np

    cur = {m["id"] for m in out if m["s"] == "current"}
    G = nx.Graph()
    for m in out:
        if m["id"] in cur:
            for dst, kind, _ in m["u"]:
                if kind == "uses" and dst in cur:
                    G.add_edge(m["id"], dst, w=1.0)
    shown = set(G.nodes)
    for i in top:
        for m in out:
            if m["id"] in shown and any(r[0] == i for r in m["r"]):
                G.add_edge(f"p{i}", m["id"], w=0.3)

    pos, boxes = {}, []
    for comp in sorted(nx.connected_components(G), key=lambda c: (-len(c), sorted(c)[0])):
        n = len(comp)
        if n == 2:
            a, b = sorted(comp)
            p = {a: np.array([0.0, 0.0]), b: np.array([1.0, 0.0])}
        else:
            p = nx.spring_layout(G.subgraph(comp), k=1.6 / math.sqrt(n), iterations=800, seed=3, weight="w")
        keys = sorted(p)
        X = np.array([p[k] for k in keys]); X -= X.min(0)
        span = max(X.max(0).max(), 1e-9)
        X *= (90 if n > 50 else 60) * math.sqrt(n) / span
        boxes.append((keys, X, X.max(0) + np.array([170.0, 40.0])))  # leave room for labels
    width, x, y, row_h = 2400.0, 0.0, 0.0, 0.0
    for keys, X, (bw, bh) in boxes:
        if x + bw > width and x > 0:
            x, y, row_h = 0.0, y + row_h, 0.0
        for k, v in zip(keys, X):
            pos[k] = [round(float(v[0] + x), 1), round(float(v[1] + y), 1)]
        x, row_h = x + bw, max(row_h, bh)
    return pos


def main(graph: str, results: str, dst: str) -> None:
    g, r = Path(graph), Path(results)
    sim_path = r / "rel_similar_to.csv"
    if not sim_path.exists():
        sim_path = g / "rel_similar_to.csv"

    fams = {f["fid"]: f for f in read(g / "families.csv")}
    mans = read(g / "manuscripts.csv")
    scores = {s["mid"]: s for s in read(r / "fuzzy" / "scores.csv")}
    newer = {e["old"]: e["new"] for e in read(g / "rel_previous_version.csv")}
    for e in read(g / "rel_subsumed_by.csv"):
        newer.setdefault(e["old"], e["new"])

    # cited human works, indexed so each title is stored once
    papers = {p["pid"]: p for p in read(g / "papers.csv")}
    names = {a["aid"]: a["name"] for a in read(g / "authors.csv")}
    authors_of = defaultdict(list)
    for e in read(g / "rel_authored.csv"):
        if e["aid"] in names:
            authors_of[e["pid"]].append(names[e["aid"]])

    cites = defaultdict(list)
    for e in read(g / "rel_cites.csv"):
        cites[e["mid"]].append((e["pid"], int(e["n_cites"] or 0)))

    paper_index, paper_rows = {}, []

    def pidx(pid: str) -> int:
        if pid not in paper_index:
            p = papers[pid]
            link = (f"https://doi.org/{p['doi']}" if p["doi"]
                    else f"https://arxiv.org/abs/{p['arxiv']}" if p["arxiv"] else "")
            paper_index[pid] = len(paper_rows)
            paper_rows.append([p["title"], p["year"], int(p["n_manuscripts"] or 0), link,
                               "; ".join(authors_of.get(pid, [])[:6])])
        return paper_index[pid]

    uses = defaultdict(list)
    for e in read(g / "rel_depends_on.csv"):
        uses[e["src"]].append([e["dst"], e["kind"], int(e["n_cites"] or 0)])

    sims = defaultdict(list)
    for e in read(sim_path):
        sims[e["a"]].append([e["b"], float(e["score"]), e["same_family"] == "True"])

    out = []
    for m in mans:
        mid, fam = m["mid"], fams.get(m["family"], {})
        sc = scores.get(mid, {})
        refs = sorted(cites.get(mid, []), key=lambda x: -x[1])[:REFS_PER_MANUSCRIPT]
        out.append({
            "id": mid,
            "t": m["title"],
            "d": m["date"],
            "s": m["status"],
            "f": m["family"],
            "lean": m["lean_formalized"] == "True",
            "wd": m["withdrawn_on"],
            "nt": int(m["n_theorems"] or 0),
            "ab": m["abstract"],
            "nw": newer.get(mid, ""),
            "risk": round(float(sc["risky"]), 2) if sc else None,
            "crit": round(float(sc["critical"]), 2) if sc else None,
            "why": sc.get("reason", ""),
            "u": uses.get(mid, []),
            "sim": sorted(sims.get(mid, []), key=lambda x: -x[1])[:SIM_PER_MANUSCRIPT],
            "r": [[pidx(pid), n] for pid, n in refs],
            "nr": len(cites.get(mid, [])),
        })

    # most-cited human works by number of citing manuscripts (any edition)
    ranked = sorted(papers, key=lambda pid: -int(papers[pid]["n_manuscripts"] or 0))[:TOP_HUMAN_WORKS]
    top = [pidx(pid) for pid in ranked]

    data = {
        "source": "https://github.com/openai/math",
        "families": {fid: [f["title"], f["discipline"], f["description"]] for fid, f in fams.items()},
        "manuscripts": out,
        "papers": paper_rows,
        "kg": {"top": top, "pos": kg_layout(out, paper_rows, top)},
    }
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    with open(dst, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
    print(f"wrote {dst}: {len(out)} manuscripts, {len(paper_rows)} cited works, "
          f"{Path(dst).stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main(*sys.argv[1:4])
