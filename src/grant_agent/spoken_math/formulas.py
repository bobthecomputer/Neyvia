"""Letter case of well-known physics formulas.

Case is not heard: a recogniser writes "F equals M A" or "P equals M V" with capitals that only mean "a letter".
When the converted formula is, letters folded to one case, a standard formula, the letters take the case the
formula is written with (F = ma, p = mv).  Symbols whose case was said ("capital delta", "small q") must keep
it, or the standard form is not used.
"""
from __future__ import annotations

import re

# canonical forms, written as the converter writes them
FORMULAS = [
    # Ampere and Gauss in integral form
    r"\oint\vec{B}\cdot d\vec{l}=\mu_{0}I_{\mathrm{enc}}", r"\oint\vec{E}\cdot d\vec{A}=\frac{Q_{\mathrm{enc}}}{\varepsilon_{0}}",
    r"\oiint\vec{E}\cdot d\vec{A}=\frac{Q_{\mathrm{enc}}}{\varepsilon_{0}}",
    # mechanics
    r"F=ma", r"\vec{F}=m\vec{a}", r"p=mv", r"\vec{p}=m\vec{v}", r"E=mc^{2}", r"W=Fd", r"W=mg", r"F=mg",
    r"a=\frac{F}{m}", r"F=kx", r"F=-kx", r"E_{p}=mgh", r"U=mgh", r"E_{k}=\frac{1}{2}mv^{2}",
    r"K=\frac{1}{2}mv^{2}", r"KE=\frac{1}{2}mv^{2}", r"v=v_{0}+at", r"x=x_{0}+vt", r"v=at", r"s=vt", r"d=vt",
    r"x=vt", r"v=\frac{d}{t}", r"v=\frac{x}{t}", r"a=\frac{v}{t}", r"v=\dot{x}", r"a=\dot{v}", r"a=\ddot{x}",
    r"v^{2}=u^{2}+2as", r"v^{2}=v_{0}^{2}+2ax", r"s=ut+\frac{1}{2}at^{2}", r"x=x_{0}+v_{0}t+\frac{1}{2}at^{2}",
    r"J=F\Delta t", r"\Delta p=F\Delta t", r"P=\frac{W}{t}", r"P=Fv", r"F=\mu N", r"f=\mu N", r"\tau=rF",
    r"\tau=I\alpha", r"L=I\omega", r"L=mvr", r"v=\omega r", r"a=\frac{v^{2}}{r}", r"F=\frac{mv^{2}}{r}",
    r"F=G\frac{Mm}{r^{2}}", r"F=\frac{GMm}{r^{2}}", r"T=\frac{2\pi}{\omega}", r"\omega=2\pi f", r"f=\frac{1}{T}",
    r"T=2\pi\sqrt{\frac{m}{k}}", r"T=2\pi\sqrt{\frac{L}{g}}", r"T=2\pi\sqrt{\frac{l}{g}}", r"\rho=\frac{m}{V}",
    r"p=\frac{F}{A}", r"P=\frac{F}{A}", r"p=\rho gh", r"P=\rho gh",
    r"x(t)=A\cos(\omega t+\varphi)", r"x(t)=A\sin(\omega t+\varphi)", r"E=\frac{1}{2}kA^{2}",
    r"U=\frac{1}{2}kx^{2}", r"W=Fd\cos\theta", r"\tau=rF\sin\theta",
    # thermo and statistical mechanics
    r"PV=nRT", r"pV=nRT", r"PV=Nk_{B}T", r"pV=Nk_{B}T", r"Q=mc\Delta T", r"\Delta U=Q-W", r"G=H-TS",
    r"F=U-TS", r"H=U+PV", r"dU=TdS-PdV", r"dU=TdS-pdV", r"S=k_{B}\ln\Omega", r"Q=mL",
    r"Z=\sum_{i}e^{-\beta E_{i}}", r"p_{i}=\frac{e^{-\beta E_{i}}}{Z}", r"F=-k_{B}T\ln Z",
    r"\left(\frac{\partial U}{\partial S}\right)_{V}=T", r"\left(\frac{\partial U}{\partial V}\right)_{S}=-p",
    r"\frac{dQ}{dt}=-kA\frac{dT}{dx}", r"P=\sigma AT^{4}", r"pV^{\gamma}=C",    # electricity and magnetism
    r"V=IR", r"I=\frac{V}{R}", r"R=\frac{V}{I}", r"P=IV", r"P=VI", r"P=I^{2}R", r"P=\frac{V^{2}}{R}", r"Q=CV",
    r"q=CV", r"C=\frac{Q}{V}", r"E=\frac{F}{q}", r"\vec{E}=\frac{\vec{F}}{q}", r"F=qE", r"\vec{F}=q\vec{E}",
    r"F=qvB", r"F=BIL", r"F=ILB", r"V=Ed", r"E=\frac{V}{d}", r"U=qV", r"W=qV", r"I=\frac{Q}{t}", r"Q=It",
    r"\Phi=BA", r"\varepsilon=-\frac{d\Phi}{dt}", r"F=qvB\sin\theta", r"F=ILB\sin\theta", r"\Phi=BA\cos\theta",
    r"\Phi_{B}=\int\vec{B}\cdot d\vec{A}", r"\Phi_{E}=\int\vec{E}\cdot d\vec{A}", r"\vec{B}=\nabla\times\vec{A}",
    r"C=\frac{\varepsilon_{0}A}{d}", r"F=k\frac{q_{1}q_{2}}{r^{2}}", r"V=k\frac{q}{r}",
    r"U=\frac{1}{2}CV^{2}", r"U=\frac{1}{2}QV", r"U=\frac{1}{2}LI^{2}", r"U=\frac{Q^{2}}{2C}", r"E=\frac{kq}{r^{2}}",
    r"F=\frac{kq_{1}q_{2}}{r^{2}}", r"\vec{F}=q\vec{v}\times\vec{B}", r"V=\frac{kq}{r}",
    # algebra
    r"x=\frac{-b\pm\sqrt{b^{2}-4ac}}{2a}", r"x=\frac{-b\pm\sqrt{\Delta}}{2a}", r"z=\frac{-b\pm\delta}{2a}",
    r"x=\frac{-b\pm\delta}{2a}", r"\Delta=b^{2}-4ac",
    # waves, optics and quantum
    r"v=f\lambda", r"c=f\lambda", r"n=\frac{c}{v}", r"E=hf", r"E=h\nu", r"E=\hbar\omega", r"p=\hbar k",
    r"\lambda=\frac{h}{p}", r"p=\frac{h}{\lambda}", r"E=pc", r"k=\frac{2\pi}{\lambda}",
    r"\omega=\frac{2\pi}{T}", r"\hat{H}=\hbar\omega\left(\hat{a}^{\dagger}\hat{a}+\frac{1}{2}\right)",
    r"y(x,t)=A\sin(kx-\omega t)", r"y(x,t)=A\cos(kx-\omega t)", r"d\sin\theta=m\lambda",
    r"\frac{\partial^{2}u}{\partial t^{2}}=c^{2}\frac{\partial^{2}u}{\partial x^{2}}",
    r"\frac{\partial^{2}u}{\partial t^{2}}=c^{2}\nabla^{2}u", r"\frac{\partial^{2}y}{\partial t^{2}}=v^{2}\frac{\partial^{2}y}{\partial x^{2}}",
    r"n_{1}\sin\theta_{1}=n_{2}\sin\theta_{2}", r"f'=f\frac{v+v_{o}}{v-v_{s}}", r"\lambda_{max}T=b",
    r"E_{n}=-\frac{13.6}{n^{2}}", r"\Delta x\Delta p\geq\frac{\hbar}{2}",
    # relativity
    r"\Delta t'=\gamma\Delta t", r"x'=\gamma(x-vt)", r"t'=\gamma\left(t-\frac{vx}{c^{2}}\right)",
    r"L=\frac{L_{0}}{\gamma}", r"E^{2}=p^{2}c^{2}+m^{2}c^{4}",
    # linear algebra written the standard way
    r"\vec{a}\cdot\vec{b}=|\vec{a}||\vec{b}|\cos\theta", r"A\vec{v}=\lambda\vec{v}", r"Av=\lambda v",
    r"M=Q\Lambda Q^{-1}", r"A=PDP^{-1}",
]

_CMD = re.compile(r"(\\[A-Za-z]+)|([A-Za-z])")
_GREEK_CAPS = {"Gamma", "Delta", "Theta", "Lambda", "Xi", "Pi", "Sigma", "Upsilon", "Phi", "Psi", "Omega"}


def _fold_tok(m: re.Match) -> str:
    if m.group(1):
        name = m.group(1)[1:]
        return "\\" + name.lower() if name in _GREEK_CAPS else m.group(1)
    return m.group(2).lower()


def fold(tex: str) -> str:
    """Letters to lower case, LaTeX commands kept (\\frac stays \\frac); capital Greek folded too."""
    tex = tex.replace("\\left", "").replace("\\right", "")
    return _CMD.sub(_fold_tok, tex).replace(" ", "")


_BY_FOLD: dict[str, str] = {}
for _f in FORMULAS:
    _BY_FOLD.setdefault(fold(_f), _f)

_EXPLICIT = re.compile(r"\b(capital|big|cap|uppercase|upper case|small|lowercase|lower case)\s+([A-Za-z]+)", re.I)
_UP = ("capital", "big", "cap", "uppercase", "upper case")


def _symbols(tex: str) -> set[str]:
    return {m.group(1) or m.group(2) for m in _CMD.finditer(tex)}


def explicit_symbols(heard: str, greek=frozenset()) -> set[str]:
    """Symbols whose case was said: 'capital delta' -> \\Delta, 'small q' -> q."""
    out: set[str] = set()
    for m in _EXPLICIT.finditer(heard):
        up = m.group(1).lower() in _UP
        w = m.group(2)
        if len(w) == 1:
            out.add(w.upper() if up else w.lower())
        elif w.lower() in greek:
            out.add("\\" + (w.lower().capitalize() if up else w.lower()))
    return out


def known_case(tex: str, said: set[str] | None = None) -> str | None:
    """The standard letter case for a known formula, or None.  Symbols whose case was said must keep it."""
    hit = _BY_FOLD.get(fold(tex))
    if hit is None or hit.replace(" ", "") == tex.replace(" ", ""):
        return None
    if said and not said <= _symbols(hit):
        return None
    return hit


def exponential_e(tex: str, said: set[str]) -> str:
    """'E to the minus beta E': a capital E raised to a power that is not a number is Euler's e (the capital is
    the recogniser's), and the e right after beta is an energy E."""
    if "e" not in said:
        tex = re.sub(r"\\beta e(?![A-Za-z^])", lambda m: "\\beta E", tex)
    if "E" not in said:
        out, i = [], 0
        for m in re.finditer(r"(?<![\\A-Za-z])E\^\{", tex):
            depth, j = 1, m.end()
            while j < len(tex) and depth:
                depth += {"{": 1, "}": -1}.get(tex[j], 0)
                j += 1
            power = tex[m.end():j - 1]
            if not re.fullmatch(r"[0-9.]+", power):
                out.append(tex[i:m.start()] + "e")
                i = m.start() + 1
        tex = "".join(out) + tex[i:]
    return tex
