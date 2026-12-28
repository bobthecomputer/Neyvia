# LAYA small model (g3-c2)

A 17 MB model that lets Neyvia answer small typed questions on the computer itself: pick one of these options, yes or no,
give a score. It runs on the processor, needs no internet and no graphics card, and usually answers in under a millisecond.

**It does not decide alone.** On kinds of tasks it was not trained on it is barely better than guessing, so Neyvia only
uses its answers as a hint and asks the main model. What LAYA answers by itself is what was taught and verified on your
own computer.

To install it, this folder must be in `.neyvia/laya` in your home folder. On a Mac or Linux:

    mkdir -p ~/.neyvia/laya && unzip ~/Downloads/laya-small-g3-c2.zip -d ~/.neyvia/laya

On Windows, in PowerShell:

    Expand-Archive "$HOME\Downloads\laya-small-g3-c2.zip" "$HOME\.neyvia\laya"

Neyvia notices it within half a minute; no restart is needed.

What was measured, and how to repeat it, is in `tools/laya/README.md` in Neyvia.
Authors and licences are in `NOTICE.md`.
