# small

LAYA's small CPU model: 48,257 trained numbers on top of a frozen word table. No torch, no download, no GPU.

- **Public API:** `SmallModel`, `chunks`, `option_texts`, `softmax`, `unit`, `words`.
- **Manual:** [neyvia.cl](../../manuals/cl/neyvia.cl).
- **Contracts:** `run modules.verify-map()`.
- **Outcome contracts:** No outcome binding yet.
- **Dependencies:** [tool.laya.laya_system1.bpe](../tool.laya.laya_system1.bpe/README.md), [tool.laya.laya_system1.contracts](../tool.laya.laya_system1.contracts/README.md), [tool.laya.laya_system1.files](../tool.laya.laya_system1.files/README.md).
- **Owner:** Neyvia / neyvia.
- **Files:** [tools/laya/laya_system1/small.py](../../tools/laya/laya_system1/small.py).
