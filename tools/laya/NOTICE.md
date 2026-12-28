# LAYA: whose work is in it

LAYA in Neyvia is built on **Laya by Convai Innovations**. Neyvia added the service, the memory, the question sets and
the small CPU model.

| Part | Author | Licence | In this repository |
|---|---|---|---|
| Laya source 0.3.4 (`laya/`) | Convai Innovations, https://github.com/NandhaKishorM/laya | Apache-2.0 | yes, unmodified |
| Laya English weights (the optional larger model) | Convai Innovations, `convaiinnovations/laya` revision `1c5edc17a7acd8701df6fc341c0d179f1c62c982` | Apache-2.0 | no |
| ModernBERT-large, the encoder inside those weights, and its tokenizer | Answer.AI, LightOn and others, `answerdotai/ModernBERT-large` | Apache-2.0 | no |
| Word table of the small model (`embedding.npy`) | derived from the Laya English weights: a fixed random projection of its 50,368 token vectors to 64 numbers, **changed by Neyvia** | Apache-2.0 | no, in the model pack |
| Trained part of the small model (`head.npz`) | Neyvia | Apache-2.0 | no, in the model pack |
| Trained numbers of the picture comparison (`capabilities/layout-head.json`) | Neyvia, trained on the Enrico and UICrit examples below | Apache-2.0 | yes |
| typed-decisions, the training data of the small model | `LocalLLaMA/typed-decisions` | Apache-2.0 | 40 cases of its test split in `bench/floor.json`, **with the released model's answers added by Neyvia** |
| Enrico, layout examples for `capabilities/layout-head.json` | Leiva, Hota and Oulasvirta, "Enrico: A Dataset for Topic Modeling of Mobile UI Designs", 2020 | MIT, as recorded when it was downloaded | no picture, only trained numbers |
| UICrit, six comparisons for the same file | Duan and others, "UICrit", 2024 | CC BY 4.0, as recorded when it was downloaded | no text, only trained numbers |
| Component notes (`capabilities/component-notes.json`) | Radix, React Aria and cmdk are the sources; the text is Neyvia's | MIT, Apache-2.0, MIT | yes, each row names its source |
| JevBench, one of the two benchmarks | its authors | MIT | no |

Fetched by the person, never shipped here: CLIP ViT-B/32 (image comparison), all-MiniLM-L6-v2 (memory search), and for
films HyperFrames, GSAP, FFmpeg, Whisper and Earshot. Open their licence pages before bundling them.
