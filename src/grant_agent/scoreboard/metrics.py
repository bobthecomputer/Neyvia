"""The fixed intent scoreboard vocabulary; definitions are also in efficiency.cl."""
METRICS = {
    'intent-rounds-to-yes': ('How often must you correct a result before accepting it?', 'Corrections per accepted piece of work, with the share accepted first time.', 'lower'),
    'intent-time-to-first-look': ('How soon do you see a first draft?', 'Seconds from the request to the first draft card.', 'lower'),
    'eyes-planted-recall': ('How many planted visual faults are caught?', 'Caught faults out of planted faults per kind, alongside false alarms on clean samples.', 'higher'),
    'ears-planted-recall': ('How many planted sound faults are caught?', 'Caught sound faults out of planted faults per kind, alongside false alarms on clean samples.', 'higher'),
    'taste-match': ("How often does the judge agree with your pick?", "Agreement on blind held-back pairs measures how well the judge follows your taste.", 'higher'),
    'same-model-lift': ('Does Neyvia help the same model make a better result?', "Your blind wins, losses and ties compare the same model with and without Neyvia.", 'higher'),
    'pause-wasted-rounds': ('How much work happens after the best version exists?', 'Extra rounds and deliveries worse than an earlier version show avoidable work.', 'lower'),
    'cost-per-yes': ('How much time and money does an accepted result take?', 'Minutes and reported dollars or clearly named API-equivalent dollars per accepted result, against bare when measured.', 'lower'),
    'memory-found': ('Do the right memories arrive?', 'Memories that arrived out of memories known to be needed.', 'higher'),
    'info-used': ('Does the model use the facts it receives?', 'Facts used in the next action out of facts handed over.', 'higher'),
    'research-right': ('How often is research right, and how long does it take?', 'Correct answers out of known-answer questions, with elapsed seconds.', 'higher'),
    'cards-answered-in-click': ('Can you answer reports with one click?', 'Reports answered with one click out of reports needing an answer.', 'higher'),
    'variety-kept': ('Are results varied, and do you pick the bold option?', 'Sameness of the last twenty results of a kind and the share of wild cards picked.', 'lower'),
}
NOT_MEASURED = 'not measured yet'
