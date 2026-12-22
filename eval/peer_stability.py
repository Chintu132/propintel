"""How much do the peer groups move when one community or one feature is taken away?

    python -m eval.peer_stability        # needs the seeded database; writes eval/reports/peers.md
"""
from pathlib import Path
from statistics import mean

from app import peers
from app.analytics import Analytics
from app.config import Settings

REPORT = Path(__file__).resolve().parent / "reports" / "peers.md"


def stability(facts, numbers):
    """Average share of the original five peers that stay, and how often the top action stays the same."""
    ids = sorted(facts)
    base = {p: [r["property_id"] for r in peers.nearest(facts, p)] for p in ids}

    def top(pid, group):
        found = peers.actions(numbers[pid], [numbers[g] for g in group])
        return found[0]["action"] if found else None

    def compare(pid, group, expected):
        return len(set(group) & set(expected)) / len(expected), top(pid, group) == top(pid, base[pid])

    community, own_peer, features = [], [], {}
    for gone in ids:
        rest = {p: f for p, f in facts.items() if p != gone}
        for pid in rest:  # the lost peer itself has to be replaced, so only the others are expected to stay
            group = [r["property_id"] for r in peers.nearest(rest, pid)]
            result = compare(pid, group, [p for p in base[pid] if p != gone])
            community.append(result)
            if gone in base[pid] and top(pid, base[pid]):
                own_peer.append(result)
    drops = {peers.FEATURES[f][0]: [f] for f in peers.FEATURES if not f.startswith("share_")}
    drops["unit mix (all four shares)"] = [f for f in peers.FEATURES if f.startswith("share_")]
    for name, gone in drops.items():
        kept = [f for f in peers.FEATURES if f not in gone]
        features[name] = [
            compare(pid, [r["property_id"] for r in peers.nearest(facts, pid, kept)], base[pid]) for pid in ids]
    share = lambda rows: (mean(r[0] for r in rows), mean(r[1] for r in rows), min(r[0] for r in rows))
    return {"community": share(community), "own_peer": share(own_peer), "own_peer_cases": len(own_peer), "features": {k: share(v) for k, v in features.items()}}


def inputs(analytics):
    """The same building facts and numbers the app uses, for the latest month."""
    def work(cur, cat):
        return analytics._building_facts(cur, cat, cat.latest), analytics._action_inputs(cur, cat, cat.latest)
    return analytics._run(work)


def report(result):
    line = lambda name, r: f"| {name} | {r[0]:.0%} | {r[2]:.0%} | {r[1]:.0%} |"
    return "\n".join([
        "# How stable are the peer groups?", "",
        "Each community has five peers, chosen by class, age, size, market rent and unit mix. This table takes one thing away and "
        "matches again. Written by `python -m eval.peer_stability` for the latest month of synthetic data.", "",
        "| Taken away | Peers that stay, average | Peers that stay, worst case | Top action unchanged |", "| --- | --- | --- | --- |",
        line("Any one community", result["community"]),
        line("One of its own peers, for communities with an action", result["own_peer"]), *(line(k[0].upper() + k[1:], v) for k, v in result["features"].items()), "",
        "When a community is taken away, only the other peers are expected to stay. The worst case is the least stable community.", "",
        f"The second row is the fairest test: {result['own_peer_cases']} cases where a community that has an action loses a peer. The first "
        "row looks better because most removals don't touch the peer group. Size matters most, so treat a group built mainly on size with care.",
        ""])


def main():
    REPORT.write_text(report(stability(*inputs(Analytics(Settings.from_env().reader_dsn)))), encoding="utf-8", newline="\n")
    print(REPORT.read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
