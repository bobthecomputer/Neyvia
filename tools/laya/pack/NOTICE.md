# Whose work is in this pack

- **Laya English** by Convai Innovations (`convaiinnovations/laya`, revision `1c5edc17a7acd8701df6fc341c0d179f1c62c982`), Apache-2.0.
  `embedding.npy` is derived from its token table and **was changed by Neyvia**: every one of the 50,368 vectors was
  reduced to 64 numbers with a fixed random projection (seed 3017). Laya also answered part of the training questions.
- **ModernBERT-large** by Answer.AI, LightOn and others (`answerdotai/ModernBERT-large`), Apache-2.0: the encoder inside
  Laya, and `tokenizer.json`, unmodified.
- **typed-decisions** (`LocalLLaMA/typed-decisions`), Apache-2.0: the training questions and answers. They are not in the pack.
- `head.npz`, the trained part, by Neyvia.

The licence text is in `LICENSE-Apache-2.0.txt`. The pack holds no conversations, screens, names or training examples.
