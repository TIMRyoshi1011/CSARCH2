import re

# (key, title) 
METHODS = [
    ("trunc", "Truncation"),
    ("up", "Round up"),
    ("down", "Round down"),
    ("rtne", "Round to nearest, ties to even"),
]

MAX_INPUT_LENGTH = 1000
MAX_SIG = 1000
MAX_POSITIONAL_EXP = 20  

# decimal: digits, optional point, optional e-exponent (e.g. 6.02e23)
_DECIMAL = re.compile(r"^([+-]?)([0-9]*)(?:\.([0-9]*))?(?:e([+-]?[0-9]+))?$", re.IGNORECASE)
# binary: 0/1 digits, optional point, optional x2^n (e.g. 1.01x2^-3)
_BINARY = re.compile(r"^([+-]?)([01]*)(?:\.([01]*))?(?:[x*×]2\^([+-]?[0-9]+))?$", re.IGNORECASE)
_INF = re.compile(r"^([+-]?)(inf|infinity|∞)$", re.IGNORECASE)
_NAN = re.compile(r"^[+-]?nan$", re.IGNORECASE)


class RoundingError(ValueError):
    """Raised when the number or the number of significant digits is invalid."""


class Number:
    """A number stored as sign x d0.d1d2... x base^exp.

    digits has no leading zeros, e.g. 0.0778 -> digits [7, 7, 8], exp -2
    (the 7 is in the 10^-2 place). special is "inf", "nan" or None.
    """

    def __init__(self, base, sign, digits=None, exp=0, special=None):
        self.base = base
        self.sign = sign
        self.digits = digits or []
        self.exp = exp
        self.special = special

    @property
    def is_zero(self):
        return self.special is None and not any(self.digits)


def parse_number(text, fmt):
    """Turn the input text into a Number. Raises RoundingError if invalid."""
    base = 2 if fmt == "binary" else 10
    s = re.sub(r"\s+", "", text or "")
    if not s:
        raise RoundingError("Please enter a number.")
    if len(s) > MAX_INPUT_LENGTH:
        raise RoundingError("Input is too long.")

    m = _INF.match(s)
    if m:
        return Number(base, -1 if m.group(1) == "-" else 1, special="inf")
    if _NAN.match(s):
        return Number(base, 1, special="nan")

    m = (_BINARY if base == 2 else _DECIMAL).match(s)
    if not m or not (m.group(2) + (m.group(3) or "")):
        if base == 2:
            raise RoundingError("Invalid binary number. Use only 0 and 1 with an optional radix point, "
                                "e.g. 1.0110101 or 1.01x2^-3.")
        raise RoundingError("Invalid decimal number. Example inputs: 2.71828, -0.7783, 1300, 6.02e23.")

    sign = -1 if m.group(1) == "-" else 1
    int_part, frac_part = m.group(2), m.group(3) or ""
    shift = int(m.group(4) or 0)  
    all_digits = int_part + frac_part

    first = next((i for i, ch in enumerate(all_digits) if ch != "0"), None)
    if first is None:
        return Number(base, sign)
    digits = [int(ch) for ch in all_digits[first:]]
    return Number(base, sign, digits, len(int_part) - 1 - first + shift)


def _compare_to_half(discarded, base):
    """Compare the discarded digits with exactly half a unit (5000... or 1000...).

    Returns -1 (below half), 0 (exactly half, a tie) or 1 (above half).
    """
    if not discarded:
        return -1
    half = base // 2  
    if discarded[0] > half:
        return 1
    if discarded[0] < half:
        return -1
    return 1 if any(discarded[1:]) else 0


def _add_one_unit(kept, exp, base):
    """Add 1 to the last kept digit, carrying to the left like addition by hand.

    If the carry goes past the first digit (e.g. 9.9 -> 10), the exponent
    goes up by 1 and the number of digits stays the same.
    """
    digits = list(kept)
    i = len(digits) - 1
    while i >= 0:
        digits[i] += 1
        if digits[i] < base:
            return digits, exp
        digits[i] = 0  
        i -= 1
    return [1] + digits[:-1], exp + 1


def _shorten(text):
    """Shorten long digit strings for the explanations."""
    return text[:10] + "…" if len(text) > 12 else text


def _decide(method, sign, inexact, half, last_kept, disc, half_text, unit, exact_note):
    """Decide whether the magnitude goes up by one unit in the last kept place.

    Returns (up, note), where note is the explanation shown on the page.
    """
    if method == "trunc":
        return False, f"Drop the extra {unit}s. " + ("Always moves toward zero." if inexact else exact_note)
    if method == "up":
        if not inexact:
            return False, "Toward +infinity. " + exact_note
        if sign > 0:
            return True, f"Toward +infinity. Any discarded value bumps the last {unit}."
        return False, "Toward +infinity. Same as chopping for negative numbers."
    if method == "down":
        if not inexact:
            return False, "Toward -infinity. " + exact_note
        if sign < 0:
            return True, f"Toward -infinity. Any discarded value bumps the last {unit} (away from zero)."
        return False, "Toward -infinity. Same as chopping for positive numbers."

    if not inexact:
        return False, exact_note
    positive = sign > 0
    if half > 0:
        return True, (f"Discarded {disc} is above half ({half_text}), so it rounds "
                      + ("up." if positive else "away from zero."))
    if half < 0:
        return False, (f"Discarded {disc} is below half ({half_text}), so it rounds "
                       + ("down." if positive else "toward zero."))
    if last_kept % 2 == 0:
        return False, (f"Discarded {disc} is exactly half, a tie. "
                       f"Last {unit} {last_kept} is already even, so it stays.")
    return True, (f"Discarded {disc} is exactly half, a tie. "
                  f"Last {unit} {last_kept} is odd, so it rounds to the even neighbour.")


def round_sig(num, n, method):
    """Round num to n significant digits/bits with one method.

    Returns (rounded Number, explanation).
    """
    if num.special:
        return num, "Special value, so every method leaves it unchanged."
    if num.is_zero:
        return Number(num.base, 1, [0] * n, 0), "Zero is exact, so no change."

    kept = (num.digits[:n] + [0] * n)[:n]
    discarded = num.digits[n:]
    inexact = any(discarded)
    half = _compare_to_half(discarded, num.base)

    disc_text = "".join(map(str, discarded))
    half_text = str(num.base // 2) + "0" * max(len(discarded) - 1, 0)  
    unit = "bit" if num.base == 2 else "digit"
    exact_note = (f"Discarded {_shorten(disc_text)} is zero, so no change." if discarded
                  else "Nothing is discarded, so no change.")

    up, note = _decide(method, num.sign, inexact, half, kept[-1],
                       _shorten(disc_text), _shorten(half_text), unit, exact_note)
    digits, exp = (_add_one_unit(kept, num.exp, num.base) if up else (kept, num.exp))
    return Number(num.base, num.sign, digits, exp), note


def to_positional(num):
    """Write a Number in positional notation, e.g. 0.778, 1300, 101.10."""
    if num.special == "nan":
        return "NaN"
    if num.special == "inf":
        return ("−" if num.sign < 0 else "+") + "∞"
    s = "".join(map(str, num.digits))
    n = len(s)
    if num.exp >= n - 1:
        out = s + "0" * (num.exp - n + 1)          
    elif num.exp < 0:
        out = "0." + "0" * (-num.exp - 1) + s       
    else:
        out = s[:num.exp + 1] + "." + s[num.exp + 1:]  
    return ("-" if num.sign < 0 and not num.is_zero else "") + out


def to_normalized(num):
    """Mantissa, base and exponent for d.ddd * base^exp."""
    s = "".join(map(str, num.digits))
    mantissa = s[0] + "." + s[1:] if len(s) > 1 else s
    sign = "-" if num.sign < 0 and not num.is_zero else ""
    return {"mantissa": sign + mantissa, "base": num.base, "exp": 0 if num.is_zero else num.exp}


def _use_positional(num):
    return bool(num.special) or abs(num.exp) <= MAX_POSITIONAL_EXP


def _display(num):
    """Value for the template: positional text, or the normalized parts."""
    if _use_positional(num):
        return {"text": to_positional(num)}
    return dict(text=None, **to_normalized(num))


def split_input(num, n):
    """Split the written-out input right after the n-th significant digit.

    e.g. 1.01101 with 4 bits -> kept "1.011", discarded "01" (shown in red).
    """
    suffix = None
    if _use_positional(num):
        text = to_positional(num)
    else:
        norm = to_normalized(num)
        text = norm["mantissa"]
        suffix = {"base": norm["base"], "exp": norm["exp"]}

    seen_nonzero, count, cut = False, 0, len(text)
    for i, ch in enumerate(text):
        if not ch.isdigit():
            continue  
        if not seen_nonzero and ch != "0":
            seen_nonzero = True  
        if seen_nonzero:
            count += 1
            if count == n:
                cut = i + 1
                break
    return {"note": None, "kept": text[:cut], "discarded": text[cut:], "suffix": suffix}


def compute_rounding(number_text, sig_text, fmt):
    """Round the input with all four methods.

    Returns {"fmt", "input", "results"} for the template.
    Raises RoundingError for invalid input.
    """
    fmt = "binary" if fmt == "binary" else "decimal"
    num = parse_number(number_text, fmt)

    unit = "bits" if fmt == "binary" else "digits"
    sig = (sig_text or "").strip()
    if not re.fullmatch(r"[0-9]+", sig) or int(sig) < 1:
        raise RoundingError(f"Number of significant {unit} must be a whole number of at least 1.")
    n = int(sig)
    if n > MAX_SIG:
        raise RoundingError(f"Please use at most {MAX_SIG} significant {unit}.")

    results = []
    for key, title in METHODS:
        rounded, note = round_sig(num, n, key)
        results.append({"key": key, "title": title, "value": _display(rounded), "note": note})

    if num.special == "nan":
        header = {"note": "NaN (special case): there is nothing to round."}
    elif num.special == "inf":
        header = {"note": to_positional(num) + " (special case): there are no digits to round."}
    elif num.is_zero:
        header = {"note": "0 (special case): zero is exact."}
    else:
        header = split_input(num, n)

    return {"fmt": fmt, "input": header, "results": results}
