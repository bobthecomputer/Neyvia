"""Stage 2 data: the spoken-math vocabulary.

Every entry maps one or more spoken phrases (lower-case words, separated by spaces;
alternatives separated by "|") to a token kind and a value.  The tokenizer matches the
longest phrase first, so "is less than or equal to" wins over "is less than".

Token kinds (what the parser sees):
  NUM  number             SYM  letter / Greek / constant (value = LaTeX)
  FN   named function     PRE  prefix construct ("the square root of", "the integral")
  BIN  binary operator    REL  relation (=, <, \\in, \\to ...)
  LOGIC iff / implies     POST postfix ("squared", "prime", "hat", "dagger")
  TOTHE power intro       SUB  subscript intro        SUP superscript intro
  OF / AT / FROM / TO / AS / OVER-like words, grouping words, separators, WORD (unknown)
"""
from __future__ import annotations

# --------------------------------------------------------------------------- letters
GREEK = {
    "alpha": r"\alpha", "beta": r"\beta", "gamma": r"\gamma", "delta": r"\delta",
    "epsilon": r"\varepsilon", "zeta": r"\zeta", "eta": r"\eta", "theta": r"\theta",
    "iota": r"\iota", "kappa": r"\kappa", "lambda": r"\lambda", "mu": r"\mu", "nu": r"\nu",
    "xi": r"\xi", "omicron": "o", "pi": r"\pi", "rho": r"\rho", "sigma": r"\sigma",
    "tau": r"\tau", "upsilon": r"\upsilon", "phi": r"\varphi", "chi": r"\chi", "psi": r"\psi",
    "omega": r"\omega", "ell": r"\ell",
}
GREEK_CAPITAL = {
    "gamma": r"\Gamma", "delta": r"\Delta", "theta": r"\Theta", "lambda": r"\Lambda",
    "xi": r"\Xi", "pi": r"\Pi", "sigma": r"\Sigma", "upsilon": r"\Upsilon", "phi": r"\Phi",
    "psi": r"\Psi", "omega": r"\Omega",
}
GREEK_VAR = {"epsilon": r"\varepsilon", "phi": r"\varphi", "theta": r"\vartheta",
             "rho": r"\varrho", "sigma": r"\varsigma", "pi": r"\varpi", "kappa": r"\varkappa"}
CAPITAL_WORDS = ("capital", "big", "upper case", "uppercase", "cap")

# --------------------------------------------------------------------------- constants
CONSTANTS = {
    "infinity|infinite|infty": r"\infty",
    "h bar|hbar|h-bar|aitch bar": r"\hbar",
    "nabla|del|grad": r"\nabla",
    "the empty set|empty set|the null set": r"\emptyset",
    "the natural numbers|natural numbers|the naturals|naturals": r"\mathbb{N}",
    "the integers|integers": r"\mathbb{Z}",
    "the rational numbers|rational numbers|the rationals|rationals": r"\mathbb{Q}",
    "the real numbers|real numbers|the reals|reals": r"\mathbb{R}",
    "the complex numbers|complex numbers": r"\mathbb{C}",
    "dots|dot dot dot|ellipsis|and so on": r"\cdots",
    "the polar jacobian|polar jacobian": r"J_{\mathrm{polar}}",
    "the spherical jacobian|spherical jacobian": r"J_{\mathrm{spherical}}",
    "the cylindrical jacobian|cylindrical jacobian": r"J_{\mathrm{cylindrical}}",
    "script e": r"\mathcal{E}",
    "script l": r"\mathcal{L}",
    "script h": r"\mathcal{H}",
    "the identity": "I",
    "constant": r"\text{constant}",
}

# --------------------------------------------------------------------------- functions
# style: "trig"  -> \sin x / \sin(\omega t + \varphi)  (parens when the argument is compound)
#        "alg"   -> \det A, \ker(\lambda I - A)        (parens only for sums / applications)
#        "paren" -> \operatorname{rank}(A)             (always parentheses)
#        "bracket" -> \mathbb{E}[X]                    (always square brackets)
FUNCTIONS = {
    "sine|sin": (r"\sin", "trig"), "cosine|cos|coz|co sign": (r"\cos", "trig"),
    "tangent|tan": (r"\tan", "trig"), "cotangent|cot": (r"\cot", "trig"),
    "secant|sec": (r"\sec", "trig"), "cosecant|csc": (r"\csc", "trig"),
    "arcsine|arc sine|arcsin": (r"\arcsin", "trig"), "arccosine|arc cosine|arccos": (r"\arccos", "trig"),
    "arctangent|arc tangent|arctan": (r"\arctan", "trig"),
    "hyperbolic sine|sinh|shine": (r"\sinh", "trig"), "hyperbolic cosine|cosh": (r"\cosh", "trig"),
    "hyperbolic tangent|tanh": (r"\tanh", "trig"),
    "natural log|natural logarithm|ln|log natural|the natural log|the natural logarithm": (r"\ln", "trig"),
    "log|logarithm": (r"\log", "trig"),
    "exp|exponential": (r"\exp", "trig"),
    "determinant|det": (r"\det", "alg"), "dimension|dim": (r"\dim", "alg"),
    "kernel|ker": (r"\ker", "alg"), "image": (r"\operatorname{im}", "alg"),
    "supremum|sup": (r"\sup", "alg"), "infimum|inf": (r"\inf", "alg"),
    "maximum|max": (r"\max", "alg"), "minimum|min": (r"\min", "alg"),
    "trace|tr": (r"\operatorname{tr}", "paren"), "rank": (r"\operatorname{rank}", "paren"),
    "span": (r"\operatorname{span}", "paren"),
    "spectrum": (r"\operatorname{Sp}", "paren"),
    "diagonal of|diag of|diag": (r"\operatorname{diag}", "paren"),
    "variance|var of": (r"\operatorname{Var}", "paren"),
    "covariance|cov": (r"\operatorname{Cov}", "paren"),
    "probability|prob|conditional probability|the conditional probability": ("P", "paren"),
    "expectation|expected value|the mean|mean": (r"\mathbb{E}", "bracket"),
    "adjugate|adjoint matrix|adj": (r"\operatorname{adj}", "alg"),
    "matrix of": (r"\operatorname{Mat}", "paren"),
    "real part|re": (r"\operatorname{Re}", "paren"), "imaginary part": (r"\operatorname{Im}", "paren"),
    "the cardinality of|cardinality of": (r"#", "card"),
    "the magnitude of|magnitude of": (r"|", "mag"),
}

# --------------------------------------------------------------------------- relations
RELATIONS = {
    "equals|equal|is equal to|equal to|are equal to|=|equals to|is equals to": "=",
    "is not equal to|not equal to|does not equal|is different from|not equals|is not equal|do not equal|unequal to": r"\neq",
    "is less than or equal to|less than or equal to|less than or equals|is at most|less or equal to|is smaller than or equal to|less than or equal": r"\leq",
    "is less than|less than|is smaller than|smaller than": "<",
    "is greater than or equal to|greater than or equal to|greater than or equals|is at least|greater or equal to|greater than or equal|is bigger than or equal to": r"\geq",
    "is greater than|greater than|is bigger than|bigger than|is larger than|exceeds|is more than|is strictly greater than": ">",
    "is much less than|much less than|is negligible compared with|negligible compared with|is negligible compared to|negligible compared to|which is negligible compared with|is small compared with": r"\ll",
    "is much greater than|much greater than": r"\gg",
    "is approximately equal to|approximately equal to|is approximately|approximately equals|approximately|is roughly|roughly equals|is about equal to": r"\approx",
    "is proportional to|proportional to|varies as": r"\propto",
    "is asymptotic to|is asymptotically equivalent to|asymptotic to|behaves like|tilde": r"\sim",
    "is identically equal to|is identical to|identically equals|is congruent to|congruent to|is equivalent to": r"\equiv",
    "is defined as|is defined to be|is defined by|colon equals|is by definition": ":=",
    "tends to|goes to|approaches|tend to|go to|tends towards|converges to|converge to|tending to|going to": r"\to",
    "tends almost surely to|converges almost surely to": r"\xrightarrow{\mathrm{a.s.}}",
    "converges in distribution to|tends in distribution to": r"\Rightarrow",
    "converges in probability to": r"\xrightarrow{P}",
    "belongs to|belong to|is in|is an element of|is a member of|element of|in|lies in|are in|is element of|belonging to|lie in|are elements of": r"\in",
    "does not belong to|do not belong to|is not in|not in|is not an element of|not an element of|not element of|is not a member of": r"\notin",
    "is a subset of|subset of|is included in|is contained in|included in|contained in|are a subset of|which are a subset of|subset|are subsets of|is a subspace of": r"\subseteq",
    "is not a subset of|not a subset of|are not subsets of|is not included in|is not contained in|not contained in|is not a subspace of": r"\nsubseteq",
    "is a proper subset of|proper subset of|is strictly included in": r"\subset",
    "is a superset of|superset of|contains": r"\supseteq",
    "maps to|goes to under|is mapped to|is sent to": r"\mapsto",
    "is perpendicular to|perpendicular to|is orthogonal to|orthogonal to|is independent of|independent of": r"\perp",
    "is parallel to|parallel to": r"\parallel",
    "becomes|is replaced by|gets": r"\leftarrow",
    "divides": r"\mid",
    "is isomorphic to|isomorphic to": r"\cong",
    "is similar to|similar to": r"\sim",
}
# relation + constant shorthands: "is finite" -> < \infty
REL_CONST = {
    "is finite|are finite": ("<", r"\infty"),
    "is positive|are positive": (">", "0"),
    "is negative|are negative": ("<", "0"),
    "is non negative|is nonnegative|is non-negative": (r"\geq", "0"),
    "is non zero|is nonzero|is non-zero": (r"\neq", "0"),
    "is nonempty|is non empty|is non-empty|is not empty|are nonempty":(r"\neq", r"\emptyset"),
    "is empty|are empty": ("=", r"\emptyset"),
}
LOGIC = {
    "if and only if|iff|exactly when|is equivalent to saying|precisely when|if and only": r"\Longleftrightarrow",
    "implies|implies that|which implies|which implies that|therefore|thus|hence|and then": r"\Rightarrow",
    "is implied by": r"\Leftarrow",
}
MAPS = "maps|from|goes from|is a map from|is a function from|maps from"

# --------------------------------------------------------------------------- operators
BINARY = {
    "plus": "+", "minus": "-", "plus or minus|plus minus|plus-minus": r"\pm",
    "minus or plus|minus plus": r"\mp",
    "times|multiplied by|multiplied with": "times",
    "over|divided by|by": "over",
    "all over|all divided by": "allover",
    "cross|cross product|cross product with|crossed with|vector product": r"\times",
    "dot|dot product|dotted with|scalar product": "dot",
    "composed with|compose|composed by|after|circle|composition": r"\circ",
    "union|cup|unioned with": r"\cup",
    "intersection|intersect|intersected with|cap|inter": r"\cap",
    "set minus|without|minus the set|set difference|set difference with": r"\setminus",
    "direct sum|oplus": r"\oplus",
    "tensor|tensor product|otimes": r"\otimes",
    "wedge|exterior product": r"\wedge",
    "cartesian product|cartesian product with|cartesian": r"\times",
    "choose": "choose",
    "given|conditioned on|given that": "given",
    "modulo": r"\bmod",
    "convolved with|convolution": "*",
    "and": "and", "or": "or",
}

POSTFIX = {
    "squared|square": ("pow", "2"), "cubed|cube": ("pow", "3"),
    "factorial": ("fact", "!"),
    "prime|primed|dash": ("prime", "'"), "double prime|double dash|prime prime": ("prime", "''"),
    "triple prime": ("prime", "'''"),
    "transpose|transposed": ("pow", "T"), "inverse|inverse image": ("pow", "-1"),
    "complement": ("pow", "c"),
    "bar|conjugate bar": ("acc", r"\overline"), "hat": ("acc", r"\hat"), "tilde": ("acc", r"\tilde"),
    "dot": ("acc", r"\dot"), "double dot": ("acc", r"\ddot"), "triple dot": ("acc", r"\dddot"),
    "dagger|adjoint": ("pow", r"\dagger"), "star|conjugate|complex conjugate": ("pow", "*"),
    "vector|arrow": ("acc", r"\vec"),
    "naught|nought|knot|zero naught": ("sub", "0"),
    "enclosed|enc": ("subtext", "enc"),
    "rev": ("subtext", "rev"),
    "ket": ("ket", ""),
}

# prefix constructs (parser decides what follows)
PREFIX = {
    "the square root of|square root of|the root of|root of|root|square root|sqrt|the square root": "sqrt",
    "the cube root of|cube root of|cube root": "cbrt",
    "the absolute value of|absolute value of|the modulus of|modulus of|abs of|abs|absolute value|mod of|the absolute value": "abs",
    "the norm of|norm of|norm|the length of|length of": "norm",
    "norm prime of|the norm prime of": "normprime",
    "the derivative of|derivative of|the first derivative of": "deriv",
    "the second derivative of|second derivative of": "deriv2",
    "the time derivative of|time derivative of": "dt_of",
    "the third derivative of|third derivative of": "deriv3",
    "the fourth derivative of|fourth derivative of": "deriv4",
    "the third partial derivative of|third partial derivative of": "pderiv3",
    "the fourth partial derivative of|fourth partial derivative of": "pderiv4",
    "differentiate|take the derivative of|the rate of change of|rate of change of": "deriv",
    "take two derivatives of|two derivatives of|take the second derivative of|differentiate twice": "deriv2",
    "partial with respect to|the partial with respect to|partial derivative with respect to|the partial derivative with respect to": "pddx",
    "integrate|integrate the function": "int",
    "the partial derivative of|partial derivative of|the partial of|partial of": "pderiv",
    "the second partial derivative of|second partial derivative of|the second partial of": "pderiv2",
    "partial|the partial": "partial",
    "partial squared|the partial squared": "partial2",
    "d by d|d over d|the derivative with respect to": "ddx",
    "d squared by d|d squared over d": "d2dx",
    "the set of|set of|the set of all|the set of the": "setof",
    "the complement of|complement of": "complement_of",
    "the transpose of|transpose of": "transpose_of",
    "the inverse of|inverse of": "inverse_of",
    "the square of|square of": "square_of",
    "the power set of|power set of": "powerset",
    "the boundary of|boundary of": "boundary",
    "the inner product of|inner product of|the scalar product of": "inner",
    "the singleton|singleton|the singleton set": "singleton",
    "swap|exchange": "swap",
    "entry|the entry|coefficient|the coefficient": "entry",
    "the interval|interval|the closed interval|closed interval|the segment": "interval",
    "the open interval|open interval": "ointerval",
    "the half open interval|half open interval": "hointerval",
    "the matrix|matrix|the matrix with entries|the matrix with rows|matrix with rows|the matrix whose rows are": "matrix",
    "the matrix with columns|matrix with columns|the matrix whose columns are": "matrix_cols",
    "the matrix with entry|the matrix with entries": "matrix_entry",
    "the determinant with rows|the determinant of the matrix with rows": "det_rows",
    "the determinant|determinant": "det",
    "the column vector|column vector": "colvec",
    "the family|family": "family",
    "ordered pairs|ordered pair|the ordered pair|the pair|pair": "pair",
    "the indicator of|indicator of|the indicator function of|the indicator": "indicator",
    "the indicator that|indicator that": "indicator_that",
    "normal": "normal",
    "the quantity|quantity|the bracket of the quantity": "quantity",
    "the fraction|fraction": "fraction",
    "the fraction with numerator|fraction with numerator|the fraction whose numerator is|a fraction with numerator": "fracnd",
    "the reciprocal of|reciprocal of|one over the|the multiplicative inverse of": "reciprocal",
    "the negative of|negative of|the opposite of": "negative_of",
    "the cube of|cube of": "cube_of",
    "the ratio of|ratio of|the quotient of|quotient of": "ratio",
    "the magnitude of|magnitude of|the modulus squared of": "abs",
    "the magnitude squared of|magnitude squared of|the absolute value squared of|the squared magnitude of": "abs2",
    "the dot product of|dot product of|the scalar product of vector": "dotprod",
    "the cross product of|cross product of|the vector product of": "crossprod",
    "the vector sum of|vector sum of": "vecsum",
    "the difference between|difference between": "diffbetween",
    "multiply": "v_multiply", "divide": "v_divide", "subtract": "v_subtract", "add": "v_add",
    "negate": "negative_of",
    "the gradient of|gradient of|gradient|grad of": "grad",
    "the divergence of|divergence of|divergence|div of|div": "div",
    "the curl of|curl of|curl|rot of": "curl",
    "the laplacian of|laplacian of|laplacian|the laplacian": "laplacian",
    "ket": "ket", "bra": "bra",
    "the bracket of|bracket of": "braket_of",
    "the commutator of|commutator of|the commutator|commutator": "commutator",
    "the anticommutator of|anticommutator of|the anticommutator": "anticommutator",
    "the expectation value of|expectation value of|the expectation value": "expval",
    "vector|the vector": "vec", "bold|boldface|bold face": "bold",
    "hat": "hat",
    "the sum|sum|the summation|summation|sums|the series sum of|the sum of|sum of": "sum",
    "the product|product": "prod",
    "the integral|integral|integrals|the integral of|integral of": "int",
    "the double integral|double integral": "iint",
    "the triple integral|triple integral": "iiint",
    "the contour integral|contour integral|the closed integral|closed integral|the closed line integral|closed line integral|the line integral around|the loop integral": "oint",
    "the closed surface integral|closed surface integral": "oiint",
    "the line integral|line integral|the surface integral|surface integral": "int",
    "the limit|limit|lim|the limit of|limit of": "lim",
    "the union|union of|the union of": "bigcup",
    "the intersection|intersection of|the intersection of": "bigcap",
    "the direct sum|direct sum of|the direct sum of": "bigoplus",
    "identity on|the identity on|identity map on": "id_on",
    "g l sub|gl sub": "gl_sub",
    "mat": "mat",
    "log base|the log base|logarithm base": "logbase",
    "it is not the case that|not|the negation of|negation of|the logical negation of": "not",
    "for all|for every|for each|for any|for all of": "forall",
    "there exists|there exist|there is|exists|there are": "exists",
    "there exists exactly 1|there is exactly 1|there exists precisely one|there exists precisely 1|there exists a unique|there exists exactly one|there is a unique|there exists one and only one|there is exactly one|there exists unique": "exists1",
    "evaluated from|evaluated between": "evalfrom",
    "one half|a half|half": "half",
    "three halves": "threehalves",
    "one third|a third": "third", "one quarter|a quarter": "quarter",
}

# --------------------------------------------------------------------------- structure words
STRUCT = {
    "open parenthesis|open paren|left parenthesis|left paren|open bracket|left bracket|open round bracket|opening parenthesis|open parentheses|parenthesis": ("LP", "("),
    "close parenthesis|close paren|right parenthesis|right paren|close bracket|right bracket|close round bracket|closing parenthesis|close parentheses|end parenthesis": ("RP", ")"),
    "open square bracket|left square bracket|open square": ("LP", "["),
    "close square bracket|right square bracket|close square": ("RP", "]"),
    "open brace|left brace|open curly bracket|open curly brace|open curly": ("LP", r"\{"),
    "close brace|right brace|close curly bracket|close curly brace|close curly": ("RP", r"\}"),
    "end|end quantity|end root|end fraction|end absolute value|end norm|end power|end exponent|end of fraction|close quantity|end of root|end sqrt|end sum|end integral|end bracket": ("END", ""),
    "comma|,": ("COMMA", ","),
    "such that|so that|so that we have|satisfying|with the property that|:": ("SUCHTHAT", ":"),
    "with|where|and where|whenever|with the condition": ("WITH", ","),
    "for": ("FOR", ""),
    "for some": ("FORSOME", ""),
    "if|suppose|assume that|if we have": ("IF", ""),
    "then": ("THEN", ""),
    "and denominator|and the denominator|and denominator is|and whose denominator is|denominator": ("DENOM", ""),
    "all squared": ("ALLPOW", "2"), "all cubed": ("ALLPOW", "3"),
    "all to the|all to the power of|all raised to the|all raised to the power of|all to the power": ("ALLTOTHE", ""),
    "all times|all multiplied by": ("ALLTIMES", ""),
    "then subtract|and then subtract": ("THENOP", "-"), "then add|and then add": ("THENOP", "+"),
    "then multiply by|and then multiply by": ("THENOP", "times"), "then divide by|and then divide by": ("THENOP", "over"),
    "then square|and then square|then square it|and square it": ("THENOP", "sq"),
    "applied to|evaluated on": ("APPLY", ""),
    "through|up to|dot dot dot up to|comma dots comma": ("THROUGH", ""),
    "sub|subscript|underscore|lower|sub of|index": ("SUB", ""),
    "end subscript|end sub|end superscript|end super|end of subscript": ("ENDSUB", ""),
    "superscript|super|upper": ("SUP", ""),
    "to the|to the power of|to the power|raised to the|raised to the power of|raised to|power|to the power of the|power of": ("TOTHE", ""),
    "of|of the": ("OF", ""),
    "at|evaluated at|at the point": ("AT", ""),
    "from": ("FROM", ""),
    "to|into|onto|and ending at|until": ("TO", ""),
    "as|when": ("AS", ""),
    "with respect to|wrt|w r t": ("WRT", ""),
    "at constant|at fixed|holding constant|keeping constant": ("ATCONST", ""),
    "and is|which is|and which is|that is|which are|and are": ("CONT", ""),
    "is|are|be": ("IS", ""),
    "the|an|holds|we have|that|so|then we have": ("FILL", ""),
    "between": ("BETWEEN", ""),
    "with lower limit|lower limit|with the lower limit|the lower limit": ("LOWERLIM", ""),
    "and upper limit|upper limit|and the upper limit|the upper limit": ("UPPERLIM", ""),
    "row": ("ROW", ""),
}

# predicate words that render as \text{ word } after a math expression ("f is injective")
PREDICATES = {
    "injective", "surjective", "bijective", "invertible", "bijection", "injection", "surjection", "isomorphism",
    "diffeomorphism", "homeomorphism", "positive", "negative", "finite", "infinite", "nonzero", "continuous", "increasing", "decreasing",
    "convex", "concave", "integrable", "measurable", "diagonalizable", "diagonalisable", "triangular",
    "symmetric", "differentiable", "bounded", "countable", "linear", "iid", "i.i.d.", "constant",
    "periodic", "odd", "even", "diagonal", "direct", "cauchy", "converges", "diverges", "monotone",
    "small", "large", "orthogonal", "unitary", "hermitian", "normalised", "normalized", "real",
    "complex", "generates", "generating", "basis", "new", "old", "nilpotent", "singular", "regular", "closed",
    "open", "compact", "connected", "uniquely", "conservative", "irrotational", "uniform",
}

# English words that are never glued letters (for splitting "ML" -> m L)
ENGLISH_SHORT = {
    "of", "to", "in", "is", "it", "as", "at", "be", "by", "do", "go", "he", "if", "me", "my", "no",
    "on", "or", "so", "up", "us", "we", "an", "am", "oh", "ok", "hi", "ah", "eh", "uh", "um", "ii",
    "pi", "mu", "nu", "xi", "ln", "re", "im", "tr", "id",
}

# units: spoken -> upright LaTeX symbol
UNITS = {
    "meter|meters|metre|metres": "m", "second|seconds|sec|secs": "s", "kilogram|kilograms|kilo|kilos": "kg",
    "gram|grams": "g", "newton|newtons": "N", "joule|joules": "J", "watt|watts": "W",
    "volt|volts": "V", "electron volt|electron volts|electronvolt|electronvolts|ev": "eV",
    "ampere|amperes|amp|amps": "A", "coulomb|coulombs": "C", "ohm|ohms": r"\Omega",
    "farad|farads": "F", "henry|henries|henrys": "H", "tesla|teslas": "T", "weber|webers": "Wb",
    "hertz": "Hz", "pascal|pascals": "Pa", "kelvin|kelvins": "K", "mole|moles|mol": "mol",
    "candela": "cd", "liter|liters|litre|litres": "L", "minute|minutes": "min", "hour|hours": "h",
    "day|days": "d", "bar": "bar", "atmosphere|atmospheres|atm": "atm", "calorie|calories": "cal",
    "radian|radians|rad": "rad", "steradian|steradians": "sr", "gauss": "G", "siemens": "S",
    "lux": "lx", "lumen|lumens": "lm", "becquerel|becquerels": "Bq", "gray|grays": "Gy",
    "sievert|sieverts": "Sv", "angstrom|angstroms": r"\text{\AA}", "light year|light years": "ly",
    "parsec|parsecs": "pc", "astronomical unit|astronomical units": "AU",
}
SI_PREFIX = {
    "yotta": "Y", "zetta": "Z", "exa": "E", "peta": "P", "tera": "T", "giga": "G", "mega": "M",
    "kilo": "k", "hecto": "h", "deca": "da", "deci": "d", "centi": "c", "milli": "m",
    "micro": r"\mu", "nano": "n", "pico": "p", "femto": "f", "atto": "a",
}
UNIT_ABBREV = {"mev": "MeV", "kev": "keV", "gev": "GeV", "tev": "TeV", "kpa": "kPa", "mpa": "MPa",
               "km": "km", "cm": "cm", "mm": "mm", "nm": "nm", "kg": "kg", "ms": "ms", "khz": "kHz",
               "mhz": "MHz", "ghz": "GHz", "hz": "Hz", "kj": "kJ", "mj": "MJ", "kw": "kW", "mw": "mW", "ma": "mA",
               "kv": "kV", "mv": "mV", "ns": "ns", "ps": "ps", "nf": "nF", "pf": "pF", "uf": r"\mu F"}
UNIT_POWER = {"squared": "2", "cubed": "3", "square": "2", "cubic": "3"}

# homophones: heard word -> math word, applied only in math context (always in math mode)
HOMOPHONES = {
    "new": "nu", "knew": "nu", "gnu": "nu", "mew": "mu", "mue": "mu", "moo": "mu", "myu": "mu",
    "sigh": "psi", "psy": "psi", "si": "psi", "sai": "psi", "psai": "psi", "sy": "psi",
    "row": "rho", "roe": "rho", "rowe": "rho", "ro": "rho", "fee": "phi", "fi": "phi", "fie": "phi",
    "phee": "phi", "fy": "phi", "pie": "pi", "pye": "pi", "tao": "tau", "tow": "tau", "taw": "tau",
    "ksi": "xi", "zai": "xi", "kai": "chi", "kye": "chi", "khi": "chi", "ky": "chi", "zita": "zeta",
    "zayta": "zeta", "beater": "beta", "bayta": "beta", "theater": "theta", "thayta": "theta",
    "thetta": "theta", "alfa": "alpha", "lamda": "lambda", "lamba": "lambda", "omiga": "omega",
    "epsilun": "epsilon", "gama": "gamma", "sigmar": "sigma", "etta": "eta", "nibla": "nabla",
    "nabler": "nabla", "nobla": "nabla", "nablah": "nabla", "dell": "del", "dagga": "dagger",
    "dager": "dagger", "naut": "naught", "squad": "squared", "cubes": "cubed", "integrall": "integral",
    "intergral": "integral", "cosign": "cosine", "co-sine": "cosine", "kosign": "cosine",
    "tangents": "tangent", "partials": "partial", "parcel": "partial", "derivate": "derivative",
    "hbar": "h bar", "agebar": "h bar", "eachbar": "h bar", "ell": "ell", "elle": "ell",
    "kets": "ket", "kett": "ket", "brah": "bra", "vectors": "vector", "lambdas": "lambda",
    "infinite": "infinity", "infiniti": "infinity", "plass": "plus", "minuss": "minus",
    # spelled-out letter names
    "gee": "g", "jay": "j", "kay": "k", "pee": "p", "tee": "t", "vee": "v", "zed": "z", "zee": "z",
    "queue": "q", "cue": "q", "bee": "b", "dee": "d", "eff": "f", "aitch": "h", "ess": "s", "em": "m",
    "en": "n", "ex": "x", "kit": "ket", "kat": "ket", "toe": "tau", "eter": "eta", "debt": "det", "deb": "det",
    "laplation": "laplacian", "vectorial": "factorial", "factorials": "factorial", "laplasian": "laplacian", "jals": "joules", "rayles": "reals", "nebla": "nabla", "nebula": "nabla", "ced": "ket", "ked": "ket", "kedsi": "ket psi", "ketpsy": "ket psi", "ketsi": "ket psi", "kitsi": "ket psi", "ray's": "reals", "rayals": "reals", "rayls": "reals", "reels": "reals", "cartaceum": "cartesian", "cartium": "cartesian", "cartesium": "cartesian", "cartician": "cartesian", "cartesean": "cartesian", "sin": "sine",
    "nauta": "naught a", "nauti": "naught", "nauty": "naught", "lounder": "lambda", "lambo": "lambda",
    "su": "sub", "car": "k", "met": "mat", "cat": "ket", "kbt": "k B T",
    "millelectron": "milli electron", "millielectron": "milli electron",
    "ada": "eta", "etter": "eta",
    "breakit": "bracket", "brequit": "bracket", "brakit": "bracket", "brackit": "bracket", "prim": "prime",
    "randrid": "hundred", "randred": "hundred", "hundrid": "hundred", "bay": "b",
}
HOMOPHONE_PAIRS = {
    ("the", "ta"): "theta", ("thee", "ta"): "theta", ("ep", "silon"): "epsilon",
    ("lamb", "da"): "lambda", ("o", "mega"): "omega", ("each", "bar"): "h bar",
    ("negative", "gradient"): "minus gradient", ("knot", "equal"): "not equal", ("hash", "bar"): "h bar", ("hash", "at"): "H hat", ("ni", "black"): "nabla", ("na", "black"): "nabla", ("nab", "black"): "nabla", ("in", "closed"): "enclosed", ("n", "closed"): "enclosed", ("eigen", "basis"): "eigenbasis", ("nygent", "basis"): "eigenbasis", ("negative", "divergence"): "minus divergence", ("negative", "curl"): "minus curl", ("negative", "grad"): "minus grad", ("age", "bar"): "h bar", ("h", "-bar"): "h bar", ("new", "bla"): "nabla", ("nab", "la"): "nabla",
    ("zee", "ta"): "zeta", ("kilo", "ohms"): "kiloohms",
    ("kilo", "ohm"): "kiloohms", ("arc", "sin"): "arcsine", ("in", "versa"): "inverse",
    ("our", "cosine"): "arccosine", ("our", "sine"): "arcsine", ("our", "sign"): "r sine", ("sub", "set"): "subset",
    ("inf", "nauti"): "infinity", ("in", "fi"): "infinity",
    ("one", "ref"): "one half", ("a", "ref"): "a half",
    ("tens", "to"): "tends to", ("intends", "almost"): "tends almost", ("of", "age"): "of h",
    ("break", "it"): "bracket", ("open", "parents"): "open parenthesis", ("close", "parents"): "close parenthesis",
    ("and", "rid"): "hundred", ("one", "randry"): "one hundred",
    ("what", "kit"): "a hat ket", ("what", "ket"): "a hat ket", ("what", "cat"): "a hat ket",
    ("day", "x"): "d x", ("day", "t"): "d t", ("day", "y"): "d y", ("day", "r"): "d r", ("day", "a"): "d a",
    ("day", "s"): "d s", ("day", "z"): "d z", ("day", "v"): "d v",
}
