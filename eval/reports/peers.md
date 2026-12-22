# How stable are the peer groups?

Each community has five peers, chosen by class, age, size, market rent and unit mix. This table takes one thing away and matches again. Written by `python -m eval.peer_stability` for the latest month of synthetic data.

| Taken away | Peers that stay, average | Peers that stay, worst case | Top action unchanged |
| --- | --- | --- | --- |
| Any one community | 99% | 80% | 100% |
| One of its own peers, for communities with an action | 100% | 100% | 100% |
| Class | 95% | 80% | 100% |
| Age | 91% | 60% | 96% |
| Size | 77% | 20% | 100% |
| Market rent | 82% | 60% | 96% |
| Unit mix (all four shares) | 94% | 80% | 100% |

When a community is taken away, only the other peers are expected to stay. The worst case is the least stable community.

The second row is the fairest test: 35 cases where a community that has an action loses a peer. The first row looks better because most removals don't touch the peer group. Size matters most, so treat a group built mainly on size with care.
