PROJECT = {"type": "string", "minLength": 1}
FRAMES = {
    "type": "array",
    "minItems": 1,
    "maxItems": 8,
    "items": {"type": "integer", "minimum": 0},
}
DEFINITIONS = [
    (
        "motion.edit",
        "Apply an atomic batch of frame-based CL lines; return timeline and finding deltas.",
        {
            "project": PROJECT,
            "lines": {"type": "string", "minLength": 1, "maxLength": 16000},
        },
        ["project", "lines"],
    ),
    (
        "motion.inspect",
        "Read timed findings or inspect an exact item by handle, including all text and keys.",
        {"project": PROJECT, "handle": {"type": "string"}},
        ["project"],
    ),
    (
        "motion.preview",
        "Render one to eight exact frames at delivery size; default to the last edit.",
        {"project": PROJECT, "frames": FRAMES},
        ["project"],
    ),
    (
        "motion.export",
        "Encode the complete composition and its audio tracks to an MP4 inside the project.",
        {"project": PROJECT, "output": {"type": "string"}},
        ["project"],
    ),
]
NAMES = {r[0] for r in DEFINITIONS}
