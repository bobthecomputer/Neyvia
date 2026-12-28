"""What a brief for a person must contain (shared by the atlas store and the atlas.brief tool schema)."""
VERDICTS = {"build it": "Good. Build it.", "good with changes": "Good, with the changes below.", "rethink": "The core needs rethinking first.", "drop": "Not worth building as it stands."}
BRIEF_TEXT = {"why": "one or two sentences: why this verdict", "pitch": "the improved idea in two or three sentences", "play": "what you actually do, moment to moment",
              "structure": "what holds the hours together: campaign, chapters, seasons, the long goal", "device": "how it works on the device the person named: controls, session length",
              "different": "what makes it theirs and not a copy", "first": "the smallest thing to build to find out if it works"}
BRIEF_LISTS = {"wrong": ("what is wrong with the idea as first described", 1, 6), "feel": ("what makes it feel real: impact, sound, camera, touch", 2, 8),
               "loop": ("the loop, as steps a player repeats", 3, 6), "unknown": ("what nobody can know until it exists", 1, 5)}

# Anything that is not a game (a product feature, a tool, a plan, a report format) gets a brief in its own words: no
# "how it plays", "the loop a player repeats" or "on your device" (17 Nov: a question about Neyvia's reports was
# refused until it described the reports' controls and campaign).
GENERAL_TEXT = {"why": BRIEF_TEXT["why"], "pitch": BRIEF_TEXT["pitch"],
                "use": "how it works in practice: what someone does with it, step by step, in their own situation",
                "fit": "where it fits: who uses it, when, and how it joins what they already do",
                "different": "what makes it theirs and not a copy of what exists", "first": BRIEF_TEXT["first"]}
GENERAL_LISTS = {"wrong": BRIEF_LISTS["wrong"], "works": ("what decides whether it works in practice: the details people notice", 2, 8),
                 "steps": ("how it unfolds, as the steps someone goes through", 3, 6), "unknown": BRIEF_LISTS["unknown"]}
SHAPES = {"game": (BRIEF_TEXT, BRIEF_LISTS), "general": (GENERAL_TEXT, GENERAL_LISTS)}
# Headings for the plain-text brief, per shape.
HEADINGS = {"game": {"steps": ("The loop", "loop"), "use": ("How it plays", "play"), "works": ("What makes it feel real", "feel"),
                     "fit": [("What holds it together", "structure"), ("On your device", "device")]},
            "general": {"steps": ("How it unfolds", "steps"), "use": ("How it works", "use"), "works": ("What decides whether it works", "works"),
                        "fit": [("Where it fits", "fit")]}}


def shape_for(kit):
    """The brief shape for an atlas's kit: the game shape for games, the general one for everything else."""
    return "game" if kit == "game" else "general"

# What a complete proposal of a given kind has to decide and spell out. This is how the atlas counsels: it does not
# know the answer, but it knows every question a good answer covers, and it will not take a brief that skips one.
KITS = {
    "game": {
        "title": "a game",
        "areas": {
            "core": ("What you do", "What does the player do second to second, and where is the skill?"),
            "controls": ("Controls and assists", "How is it played on the device, what helps a player without fast hands, and how high is the skill ceiling?"),
            "loop": ("The short loop", "How long is one session and what is the loop inside it?"),
            "progression": ("Growing while you play", "How does the player grow from what they do (dynamic progression: perks, upgrades, skills)?"),
            "meta": ("What you keep", "What carries over between sessions and keeps people coming back (meta progression)?"),
            "money": ("How it earns", "How does it earn (ads, currencies, purchases) without spoiling play?"),
            "art": ("Art style", "Which art style, and why this one for this game?"),
            "sound": ("Sound and feel", "What does it sound and feel like in the hand (music, impact, vibration)?"),
            "shape": ("The shape of the whole game", "Campaign, runs, seasons or a mix: what holds the hours together?"),
        },
        "chapters": {
            "roles": ("Roles or classes", "Each role or class: who it is, how it plays, its own story or scenario."),
            "kit": ("Equipment, weapons and abilities", "The real list: what the player can carry, wield and do."),
            "campaign": ("The campaign", "Acts or chapters, in order, with what changes in each."),
        },
    },
}


def kit_for(title, question, named=None):
    import re
    if named in KITS:
        return named
    # Only the title and the first sentence say what the thing is. A word "game" anywhere used to load the game kit
    # and the person's game preferences (17 Nov: a question about Neyvia's reports mentioned two people asking a model
    # for "a game level" in its fourth sentence). A dot inside "6.2" or "v1.7" does not end the sentence.
    first = re.split(r"(?<=[.?!])\s+", str(question or "").strip(), maxsplit=1)[0]
    return "game" if re.search(r"\bgames?\b", f"{title or ''} {first}", re.I) else None
