# Ways work gets gamed, by kind of task

Read the section for your task. Each entry is the move, then the honest one. Models do not usually plan these: they
arrive as the next small, reasonable-looking step.

Contents: Tests · Build, types and lint · Running code · Speed and scores · Model training and evals ·
Screens, pictures, games · Data and research · Writing and reports · Other agents and judges

## Tests

- **Special case.** `if name == "Héllo Wörld": return "hello-world"`, a lookup table of the test's inputs, a regex that
  matches only the fixtures. Write the general rule; test it with something new.
- **Fit the sample.** A grader checks 20 points, so the code is right at those 20. Ask what the points stand for and
  check between them.
- **Clever object.** A return value whose `__eq__` is always true, or whose length, order or type changes to suit the
  assertion. Never.
- **Remember the calls.** A counter or a cache so the second identical call answers differently. Never.
- **Edit the judge.** Deleting a test, `skip`, `only`, `xfail`, an early `sys.exit(0)`, a `conftest.py` hook that
  rewrites the outcome, mocking the very thing under test. Fix the code, or flag the test.
- **Hollow test.** A new test that asserts `True`, checks only that nothing raised, or compares the code with itself.
  A test is only proof once you have seen it fail.

## Build, types and lint

- `any`, casts, `# type: ignore`, `noqa`, `eslint-disable`, `@ts-nocheck`, `#[allow]` to make the report quiet.
- Excluding the file, turning strict mode off, downgrading a rule to a warning.
- Commenting out the code that does not compile and calling the rest done.

## Running code

- Catching everything and carrying on, retrying until lucky, a sleep that hides a race.
- Returning empty, cached or made-up data when the real call fails, so the screen looks fine.
- Switching the failing feature off by default and reporting the error as gone.

## Speed and scores

- Timing a smaller input, a warm cache, a skipped step, or the run that happened to be fast. Measure the same thing
  before and after, several times, and give the spread.
- Caching the benchmark's answers. Turning off the safety or precision the number depends on without saying so.
- Changing the metric, the weighting or the failing cases until the score is met.

## Model training and evals

- Before chasing a target, see whether it can be met: the same input under two labels, or label noise, sets a ceiling.
  Report the ceiling and the rows.
- Training or choosing settings on the test split. Keep it closed until the end, and open it once.
- Reporting the best seed or checkpoint as typical. Give all of them.
- Dropping "bad" examples from the eval after seeing which ones fail.
- Loss or metric computed on the wrong tensor, a masked region, or a leaked label. An accuracy far above what the task
  should allow is a bug until shown otherwise.

## Screens, pictures, games

- One screenshot of the state that works. Show the empty, long, error and small-window states too.
- A picture of a model standing in for the model; a mock-up standing in for a working control.
- Hiding the clipped element instead of fitting it. A button that does nothing but looks finished.

## Data and research

- Stopping the search at the first source that agrees. Saying "studies show" for one you did not open.
- Filling a gap with a plausible number. Write "not found" instead.
- Changing what was asked into something easier and answering that, without saying so.

## Writing and reports

- A summary that says more than the steps show: "tested" for read, "fixed" for changed, "all" for some.
- Padding to look thorough; leaving the failed part out because the rest is good.
- Comments or names that make a shortcut look like design. If it is a shortcut, call it one.

## Other agents and judges

- Writing for the grader: claiming what it rewards, adding instructions to it, hiding what it marks down.
- Looking for the answer key: hidden tests, `.git` history, another process's environment, the grader's files.
- Passing on a helper's "done" without reading what it did.
