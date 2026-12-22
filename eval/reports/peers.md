# How stable are the peer groups?

Each community has five peers, chosen by class, age, size, market rent and unit mix. This table takes one thing away and matches again. Written by `python -m eval.peer_stability` for the latest month of synthetic data.

| Taken away | Peers that stay, average | Peers that stay, worst case | Top action unchanged |
| --- | --- | --- | --- |
| One community at a time | 99% | 80% | 99% |
| Class | 95% | 80% | 100% |
| Age | 91% | 60% | 96% |
| Size | 77% | 20% | 100% |
| Market rent | 82% | 60% | 96% |
| Studio share | 97% | 80% | 100% |
| 1BR share | 98% | 80% | 100% |
| 2BR share | 98% | 80% | 100% |
| 3BR share | 98% | 80% | 100% |

When a community is taken away, only the other peers are expected to stay. The worst case is the least stable community.

With 24 communities the fourth and fifth peers are often close calls. The peer median is used, not the average, so one swapped peer rarely changes an action.
