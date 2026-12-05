import re
from fractions import Fraction

from flask import Flask, render_template, redirect, url_for, request

from rounding import RoundingError, compute_rounding

app = Flask(
    __name__,
    template_folder="public",
    static_folder="public",
    static_url_path="/static"
)

BIAS = 127
MANTISSA_BITS = 23
MAX_EXP = 127            # largest unbiased exponent of a normal number
MIN_EXP = -126           # smallest unbiased exponent of a normal number
MAX_INPUT_LENGTH = 64

# keys are the values used by the <select> in index.html
ROUNDING_MODES = {
    "chop": "Truncation (chopping)",
    "up": "Round up (toward +∞)",
    "down": "Round down (toward −∞)",
    "nearest": "Round to nearest, ties to even",
}

# digits, optional fraction, optional exponent of at most 3 digits
_NUMBER = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d{1,3})?$", re.IGNORECASE)


class ConversionError(ValueError):
    """Raised when the input is not a valid decimal number."""


def _floor_log2(x):
    """Largest integer e such that 2**e <= x, for a positive Fraction."""
    e = x.numerator.bit_length() - x.denominator.bit_length()
    if Fraction(2) ** e > x:
        e -= 1
    return e


def _kind(sign, exp_field, mant_field):
    """Label shown beside the heading: Finite, or which special case it is."""
    if exp_field == 0:
        if mant_field == 0:
            return "Special case: Negative Zero" if sign else "Special case: Positive Zero"
        return "Special case: Denormalized"
    if exp_field == 0xFF:
        if mant_field == 0:
            return "Special case: Negative Infinity" if sign else "Special case: Positive Infinity"
        return "Special case: NaN"
    return "Finite"


def _pack(sign, exp_field, mant_field):
    sign_bit = str(sign)
    exp_bits = format(exp_field, "08b")
    mant_bits = format(mant_field, "023b")
    value = (sign << 31) | (exp_field << 23) | mant_field
    return {
        "sign": sign_bit,
        "exponent": exp_bits,
        "mantissa": mant_bits,
        "binary": f"{sign_bit} {exp_bits} {mant_bits}",
        "hex": "0x" + format(value, "08X"),
        "kind": _kind(sign, exp_field, mant_field),
    }


def _nan():
    return _pack(0, 0xFF, 1 << 22) 


def _inf(sign):
    return _pack(sign, 0xFF, 0)


def _zero(sign):
    return _pack(sign, 0, 0)


def _overflow(sign, mode):
    """Result when the magnitude is too large for binary32 (depends on method)."""
    to_infinity = (mode == "nearest"
                   or (mode == "up" and sign == 0)
                   or (mode == "down" and sign == 1))
    if to_infinity:
        return _inf(sign)
    return _pack(sign, 0xFE, (1 << MANTISSA_BITS) - 1)                   # largest finite


def _should_increment(sign, q, rem, mode):
    """Should the kept magnitude q be increased by one unit in the last place?"""
    if rem == 0 or mode == "chop":
        return False
    if mode == "up":
        return sign == 0
    if mode == "down":
        return sign == 1
    half = Fraction(1, 2)
    if rem > half:
        return True
    if rem < half:
        return False
    return q % 2 == 1


def _round_pack(sign, x, mode):
    """Round the exact magnitude x (a Fraction) to binary32.

    Returns (result, info). `info` describes what the rounding did so the
    step-by-step solution can explain it.
    """
    info = {"overflow": False, "q": 0, "e_eff": 0, "rem": Fraction(0),
            "inc": False, "carry": False, "denormal": False, "underflow": False,
            "exp": None}

    if x == 0:
        return _zero(sign), info

    e = _floor_log2(x)
    info["exp"] = e

    # Too large before rounding even starts
    if e > MAX_EXP:
        info["overflow"] = True
        return _overflow(sign, mode), info

    e_eff = max(e, MIN_EXP)                              # denormals use -126
    scaled = x / Fraction(2) ** (e_eff - MANTISSA_BITS)  # in units of the last place
    q = scaled.numerator // scaled.denominator
    rem = scaled - q
    inc = _should_increment(sign, q, rem, mode)

    info.update(q=q, e_eff=e_eff, rem=rem, inc=inc, denormal=e < MIN_EXP)

    if inc:
        q += 1
    if q >= 1 << (MANTISSA_BITS + 1):                    # carried into the next exponent
        q >>= 1
        e_eff += 1
        info["carry"] = True

    if q == 0:
        info["underflow"] = True
        return _zero(sign), info
    if q < 1 << MANTISSA_BITS:                           # denormal
        return _pack(sign, 0, q), info

    exp_field = e_eff + BIAS
    if exp_field >= 0xFF:                                # rounded up past the largest number
        info["overflow"] = True
        return _inf(sign), info
    return _pack(sign, exp_field, q - (1 << MANTISSA_BITS)), info


def decimal_to_binary32(text):
    """Convert a decimal string to IEEE 754 single precision.

    Returns a dict with: sign, exponent, mantissa, binary, hex, kind.
    Raises ConversionError for invalid input.
    """
    s = (text or "").strip()
    if not s:
        raise ConversionError("Please enter a decimal number.")
    if len(s) > MAX_INPUT_LENGTH:
        raise ConversionError("Input is too long.")

    low = s.lower()

    # Special values
    if low in ("nan", "+nan", "-nan"):
        return _nan()
    if low in ("inf", "+inf", "infinity", "+infinity"):
        return _inf(0)
    if low in ("-inf", "-infinity"):
        return _inf(1)

    if not _NUMBER.match(s):
        raise ConversionError(
            "Enter a decimal number such as 12.375, -0.1, 1e-5, Infinity or NaN."
        )

    sign = 1 if s.startswith("-") else 0
    x = abs(Fraction(s.lstrip("+-")))
    result, _ = _round_pack(sign, x, "nearest")
    return result

# Arithmetic (addition and multiplication) with step-by-step solution

def _decode(r):
    """Split a binary32 result dict into sign / class / significand / exponent."""
    sign = int(r["sign"])
    exp_field = int(r["exponent"], 2)
    mant = int(r["mantissa"], 2)
    if exp_field == 0xFF:
        return {"sign": sign, "cls": "inf" if mant == 0 else "nan"}
    if exp_field == 0:
        if mant == 0:
            return {"sign": sign, "cls": "zero", "sig": 0, "exp": MIN_EXP, "denormal": False}
        return {"sign": sign, "cls": "finite", "sig": mant, "exp": MIN_EXP, "denormal": True}
    return {"sign": sign, "cls": "finite", "sig": (1 << MANTISSA_BITS) | mant,
            "exp": exp_field - BIAS, "denormal": False}


def _squeeze(text):
    """Shorten very long runs of zeros so lines stay readable."""
    return re.sub(r"0{40,}", lambda m: "[%d zeros]" % len(m.group()), text)


def _fmt_sig(value, frac_bits):
    """Show the integer `value` as a binary number with `frac_bits` fraction bits."""
    whole = value >> frac_bits
    frac = format(value & ((1 << frac_bits) - 1), "b").zfill(frac_bits) if frac_bits else ""
    return _squeeze(format(whole, "b") + "." + (frac.rstrip("0") or "0"))


def _frac_bits(r, limit=200):
    """Binary digits after the point for a Fraction 0 <= r < 1."""
    bits = ""
    while r and len(bits) < limit:
        r *= 2
        if r >= 1:
            bits += "1"
            r -= 1
        else:
            bits += "0"
    return bits


def _sgn(sign):
    return "−" if sign else "+"


def _decimal_string(r):
    """Decimal value of a binary32 result."""
    d = _decode(r)
    if d["cls"] == "nan":
        return "NaN"
    if d["cls"] == "inf":
        return "-Infinity" if d["sign"] else "Infinity"
    if d["cls"] == "zero":
        return "-0" if d["sign"] else "0"
    value = float(Fraction(d["sig"]) * Fraction(2) ** (d["exp"] - MANTISSA_BITS))
    if d["sign"]:
        value = -value
    if value == int(value) and abs(value) < 1e16:
        return str(int(value))
    return repr(value)


def _operand_value(d):
    return (-1 if d["sign"] else 1) * Fraction(d["sig"]) * Fraction(2) ** (d["exp"] - MANTISSA_BITS)


def _describe_special(d):
    return {"nan": "NaN", "inf": ("−" if d["sign"] else "+") + "Infinity",
            "zero": ("−" if d["sign"] else "+") + "0", "finite": "a finite number"}[d["cls"]]


def _special_case(op, da, db, ra, rb, mode):
    """Handle NaN / Infinity / zero operands. Returns (result, lines) or None."""
    ca, cb = da["cls"], db["cls"]
    if ca == "finite" and cb == "finite":
        return None
    lines = [f"A is {_describe_special(da)}, B is {_describe_special(db)}."]

    if "nan" in (ca, cb):
        lines.append("An operand is NaN, so the result is NaN.")
        return _nan(), lines

    if op == "add":
        if ca == "inf" and cb == "inf":
            if da["sign"] != db["sign"]:
                lines.append("Infinity + (−Infinity) is undefined, so the result is NaN.")
                return _nan(), lines
            lines.append("Both operands are infinity with the same sign, so the result is that infinity.")
            return _inf(da["sign"]), lines
        if ca == "inf" or cb == "inf":
            inf = da if ca == "inf" else db
            lines.append("One operand is infinity, so the result is that infinity.")
            return _inf(inf["sign"]), lines
        if ca == "zero" and cb == "zero":
            sign = da["sign"] if da["sign"] == db["sign"] else (1 if mode == "down" else 0)
            lines.append("Both operands are zero. Same signs keep the sign; different signs give "
                         "+0 (or −0 when rounding down).")
            return _zero(sign), lines
        other, name = (rb, "B") if ca == "zero" else (ra, "A")
        lines.append(f"One operand is zero, so the result is operand {name} unchanged.")
        return dict(other), lines

    # multiplication
    sign = da["sign"] ^ db["sign"]
    if (ca == "inf" and cb == "zero") or (ca == "zero" and cb == "inf"):
        lines.append("Infinity × 0 is undefined, so the result is NaN.")
        return _nan(), lines
    if ca == "inf" or cb == "inf":
        lines.append(f"Infinity times a non-zero number is infinity. Sign = {da['sign']} ⊕ {db['sign']} = {sign}.")
        return _inf(sign), lines
    lines.append(f"Zero times a finite number is zero. Sign = {da['sign']} ⊕ {db['sign']} = {sign}.")
    return _zero(sign), lines


def _round_lines(sign, info, mode):
    """Explain what the rounding step did."""
    lines = [f"Rounding method: {ROUNDING_MODES[mode]}."]

    if info["overflow"]:
        if info["exp"] is not None and info["exp"] > MAX_EXP:
            lines.append(f"The exponent {info['exp']} is larger than {MAX_EXP}, so the result overflows.")
        else:
            lines.append("Rounding up carried the exponent past 127, so the result overflows.")
        return lines

    q, rem, e_eff = info["q"], info["rem"], info["e_eff"]
    lines.append(f"Kept bits (23 fraction bits): {_fmt_sig(q, MANTISSA_BITS)} × 2^{e_eff}")
    bits = _frac_bits(rem)
    lines.append("Discarded bits: ." + bits if bits else
                 "Discarded bits: none (the value fits in 23 fraction bits).")

    if rem == 0:
        lines.append("Nothing is discarded, so the result is exact and every rounding method agrees.")
    elif mode == "chop":
        lines.append("Truncation: drop the discarded bits (the value moves toward zero).")
    elif mode == "up":
        if sign == 0:
            lines.append("Round up (toward +∞): the result is positive and bits are discarded, "
                         "so add 1 to the last kept bit.")
        else:
            lines.append("Round up (toward +∞): the result is negative, so the magnitude is "
                         "truncated (it moves toward zero).")
    elif mode == "down":
        if sign == 1:
            lines.append("Round down (toward −∞): the result is negative and bits are discarded, "
                         "so add 1 to the last kept bit of the magnitude.")
        else:
            lines.append("Round down (toward −∞): the result is positive, so drop the discarded bits.")
    else:
        half = Fraction(1, 2)
        if rem > half:
            lines.append("Round to nearest: the discarded part is more than half, "
                         "so add 1 to the last kept bit.")
        elif rem < half:
            lines.append("Round to nearest: the discarded part is less than half, "
                         "so drop the discarded bits.")
        elif q % 2 == 1:
            lines.append("Round to nearest: the discarded part is exactly half (a tie) and the last "
                         "kept bit is 1 (odd), so add 1 to make it even.")
        else:
            lines.append("Round to nearest: the discarded part is exactly half (a tie) and the last "
                         "kept bit is 0 (even), so drop the discarded bits.")

    if info["inc"]:
        lines.append(f"After adding 1: {_fmt_sig(q + 1, MANTISSA_BITS)} × 2^{e_eff}")
    if info["carry"]:
        lines.append("Adding 1 carried into a new leading bit, so shift right 1 bit and add 1 to the exponent.")
    if info["denormal"]:
        lines.append("The value is smaller than 2^−126, so it is stored as a denormal number "
                     "(exponent field 0, fewer significant bits).")
    if info["underflow"]:
        lines.append("All significant bits are lost, so the result underflows to zero.")
    return lines


def _pack_lines(res):
    """Explain how the final bit pattern is assembled."""
    exp_field = int(res["exponent"], 2)
    lines = [f"Sign bit = {res['sign']} ({'negative' if res['sign'] == '1' else 'positive'})."]
    if exp_field == 0:
        lines.append("Biased exponent = 00000000 (zero or denormal).")
    elif exp_field == 0xFF:
        lines.append("Biased exponent = 11111111 (infinity or NaN).")
    else:
        lines.append(f"Biased exponent = {exp_field - BIAS} + 127 = {exp_field} = {res['exponent']}.")
    lines.append(f"Mantissa (23 bits, leading 1 not stored) = {res['mantissa']}.")
    lines.append(f"Result = {res['binary']} = {res['hex']} = {res['decimal']}")
    return lines

# Hexadecimal input and hexadecimal step-by-step solution

_HEX_INPUT = re.compile(r"^(?:0x)?([0-9a-f]{8})$", re.IGNORECASE)
_HEX_DIGITS = "0123456789ABCDEF"


def hex_to_binary32(text):
    """Read an 8-digit IEEE 754 hex pattern such as 0x3FC00000."""
    s = (text or "").strip().replace(" ", "").replace("_", "")
    if not s:
        raise ConversionError("Please enter a hexadecimal number.")
    m = _HEX_INPUT.match(s)
    if not m:
        raise ConversionError("Enter exactly 8 hexadecimal digits, such as 0x3FC00000 or 3FC00000.")
    bits = int(m.group(1), 16)
    return _pack(bits >> 31, (bits >> 23) & 0xFF, bits & 0x7FFFFF)


def _hex_frac(r, limit=16):
    """Hex digits after the point for a Fraction 0 <= r < 1."""
    digits = ""
    while r and len(digits) < limit:
        r *= 16
        d = r.numerator // r.denominator
        digits += _HEX_DIGITS[d]
        r -= d
    return (digits or "0") + ("…" if r else "")


def _hexf(value, exp=None):
    """Hex-float notation: 0x1.8p+1 means 1.8 (hex) × 2^1."""
    if value == 0:
        return "0x0.0p+0"
    sign = "-" if value < 0 else ""
    mag = abs(value)
    if exp is None:
        exp = _floor_log2(mag)
    sig = mag / Fraction(2) ** exp
    whole = sig.numerator // sig.denominator
    return f"{sign}0x{whole:X}.{_hex_frac(sig - whole)}p{exp:+d}"


def _hex_operand_step(name, text, r, d, fmt):
    h = r["hex"]
    bits = int(h, 16)
    ef, mf = (bits >> 23) & 0xFF, bits & 0x7FFFFF
    if fmt == "hex":
        lines = [f"Input (hexadecimal): {h}"]
    else:
        lines = [f"Input (decimal): {text.strip()} → nearest binary32 value = {h}"]
    lines += ["Split the 32-bit pattern into its fields:",
              f"  sign     = {h} >> 31 = {bits >> 31}",
              f"  exponent = ({h} >> 23) AND 0xFF = 0x{ef:02X} ({ef})",
              f"  fraction = {h} AND 0x7FFFFF = 0x{mf:06X}"]
    if d["cls"] == "nan":
        lines.append("Exponent 0xFF with a non-zero fraction → NaN.")
    elif d["cls"] == "inf":
        lines.append(f"Exponent 0xFF with fraction 0 → {_sgn(d['sign'])}Infinity.")
    elif d["cls"] == "zero":
        lines.append(f"Exponent 0 with fraction 0 → {_sgn(d['sign'])}0.")
    elif d["denormal"]:
        v = _operand_value(d)
        lines.append("Exponent 0 with a non-zero fraction → denormal (no hidden 1, exponent −126):")
        lines.append(f"  value = {_hexf(v, MIN_EXP)} = {_hexf(v)}")
    else:
        lines.append(f"Unbiased exponent = 0x{ef:02X} − 0x7F = {ef - BIAS}")
        lines.append(f"  value = 1.fraction × 2^{ef - BIAS} = {_hexf(_operand_value(d))}")
    return {"title": f"Write operand {name} in hexadecimal", "lines": lines}


def _hex_arith_steps(op, da, db):
    """Exact addition or multiplication shown in hex-float notation."""
    va, vb = _operand_value(da), _operand_value(db)
    ea, eb = _floor_log2(abs(va)), _floor_log2(abs(vb))
    steps = []

    if op == "add":
        big = max(ea, eb)
        exact = va + vb
        lines = [f"A = {_hexf(va)}   B = {_hexf(vb)}"]
        if ea == eb:
            lines.append("The exponents are equal, so no shifting is needed.")
        else:
            lines.append(f"Shift operand {'B' if eb < ea else 'A'} right by {abs(ea - eb)} bit(s) "
                         f"so both use 2^{big}:")
            lines.append(f"A = {_hexf(va, big)}   B = {_hexf(vb, big)}")
        steps.append({"title": "Align the exponents", "lines": lines})
        steps.append({"title": "Add the significands (exact, no rounding yet)", "lines": [
            f"    {'+' if va > 0 else ''}{_hexf(va, big)}",
            f"  + {'+' if vb > 0 else ''}{_hexf(vb, big)}",
            f"  = {'+' if exact >= 0 else ''}{_hexf(exact, big)}",
        ]})
        e_ref, what = big, "sum"
    else:
        exact = va * vb
        sa, sb = abs(va) / Fraction(2) ** ea, abs(vb) / Fraction(2) ** eb
        steps.append({"title": "Multiply the significands and add the exponents", "lines": [
            f"sign = {da['sign']} XOR {db['sign']} = {da['sign'] ^ db['sign']}",
            f"significand: {_hexf(sa, 0)[:-3]} × {_hexf(sb, 0)[:-3]} = {_hexf(sa * sb, 0)[:-3]}",
            f"exponent: ({ea}) + ({eb}) = {ea + eb}",
            f"product = {_hexf(exact, ea + eb)} (exact, no rounding yet)",
        ]})
        e_ref, what = ea + eb, "product"

    if exact != 0:
        e_new = _floor_log2(abs(exact))
        if e_new > e_ref:
            how = f"The {what} is 0x2 or more, so shift right {e_new - e_ref} bit(s)."
        elif e_new < e_ref:
            how = f"The {what} is below 0x1, so shift left {e_ref - e_new} bit(s)."
        else:
            how = f"The {what} is already in 0x1.xxx form."
        steps.append({"title": "Normalize", "lines": [how, f"Exact result = {_hexf(exact)}"]})
    return steps


def _hex_round_lines(sign, info, mode):
    lines = [f"Rounding method: {ROUNDING_MODES[mode]}."]
    if info["exp"] is not None and info["exp"] > MAX_EXP:
        lines.append(f"The exponent {info['exp']} is larger than {MAX_EXP}, so the result overflows.")
        return lines

    q, rem = info["q"], info["rem"]
    lines.append(f"binary32 keeps 24 significant bits, so 1 ULP = 2^{info['e_eff'] - MANTISSA_BITS}.")
    if info["denormal"]:
        lines.append("The value is below 2^−126, so it becomes a denormal (fewer significant bits).")
    lines.append(f"Kept significand = 0x{q:06X}")
    if rem == 0:
        lines.append("Discarded part = 0, so the result is exact.")
        return lines

    half = Fraction(1, 2)
    size = "more than half" if rem > half else "less than half" if rem < half else "exactly half (a tie)"
    lines.append(f"Discarded part = 0x0.{_hex_frac(rem)} ULP ({size}; 0x0.8 = one half)")
    if mode == "chop":
        why = "truncation always drops it"
    elif mode in ("up", "down"):
        why = f"rounding toward {'+∞' if mode == 'up' else '−∞'} and the result is {'negative' if sign else 'positive'}"
    elif rem != half:
        why = f"the discarded part is {size}"
    else:
        why = f"tie, and 0x{q:06X} is {'odd' if q % 2 else 'even'}"
    if info["inc"]:
        lines.append(f"Add 1 ULP ({why}) → 0x{q + 1:06X}")
    else:
        lines.append(f"Drop the discarded part ({why}) → 0x{q:06X}")
    if info["carry"]:
        lines.append("0x1000000 has 25 bits, so shift right 1 bit and add 1 to the exponent → 0x800000")
    if info["overflow"]:
        lines.append("Rounding went past the largest number, so the result overflows to infinity.")
    if info["underflow"]:
        lines.append("Nothing is left, so the result underflows to zero.")
    return lines


def _hex_pack_lines(res):
    bits = int(res["hex"], 16)
    sign, ef, mf = bits >> 31, (bits >> 23) & 0xFF, bits & 0x7FFFFF
    lines = [f"sign bit: {sign} → 0x{sign << 31:08X}"]
    if 0 < ef < 0xFF:
        lines.append(f"exponent field: E + 127 = {ef - BIAS} + 127 = {ef} = 0x{ef:02X} "
                     f"→ 0x{ef:02X} × 0x800000 = 0x{ef << 23:08X}")
        lines.append(f"fraction field: 0x{mf | 0x800000:06X} − 0x800000 (drop the hidden 1) = 0x{mf:06X}")
    else:
        lines.append(f"exponent field: 0x{ef:02X} → 0x{ef << 23:08X}")
        lines.append(f"fraction field: 0x{mf:06X}")
    lines.append(f"0x{sign << 31:08X} + 0x{ef << 23:08X} + 0x{mf:06X} = {res['hex']}")
    return lines


def _hex_final_step(res, rounded):
    lines = [f"{res['hex']}  ({res['kind']})"]
    if rounded:
        lines.append("The exact result could not be stored in binary32, so it was rounded.")
    return {"title": "Final answer (hexadecimal)", "lines": lines}
def compute_arithmetic(a_text, b_text, op, mode, fmt="decimal"):
    """Add or multiply two decimal operands in binary32.

    Returns {"result": {...}, "steps": [{"title", "lines"}, ...]}.
    Raises ConversionError if an operand is not a valid decimal number.
    """
    if op not in ("add", "mul"):
        op = "add"
    if mode not in ROUNDING_MODES:
        mode = "nearest"
    convert = hex_to_binary32 if fmt == "hex" else decimal_to_binary32

    try:
        ra = convert(a_text)
    except ConversionError as err:
        raise ConversionError(f"Operand A: {err}")
    try:
        rb = convert(b_text)
    except ConversionError as err:
        raise ConversionError(f"Operand B: {err}")
    ra["decimal"] = _decimal_string(ra)
    rb["decimal"] = _decimal_string(rb)
    da, db = _decode(ra), _decode(rb)

    steps = []
    hex_steps = [_hex_operand_step("A", a_text, ra, da, fmt),
                 _hex_operand_step("B", b_text, rb, db, fmt)]

    # Step 1: convert the operands
    if fmt == "hex":
        lines = ["Each hexadecimal operand is already an IEEE 754 binary32 pattern."]
    else:
        lines = ["Each decimal operand is converted to binary32 with round to nearest, ties to even."]
    for name, text, r, d in (("A", a_text, ra, da), ("B", b_text, rb, db)):
        line = f"{name} = {text.strip()} → {r['binary']} ({r['hex']})"
        if fmt != "hex" and d["cls"] == "finite" and _NUMBER.match(text.strip()):
            if Fraction(text.strip().lstrip("+")) != _operand_value(d):
                line += f". Not exactly representable, stored value = {r['decimal']}"
        lines.append(line)
    steps.append({"title": "Convert the operands to IEEE 754 binary32", "lines": lines})

    special = _special_case(op, da, db, ra, rb, mode)
    if special:
        res, lines = special
        res["decimal"] = _decimal_string(res)
        steps.append({"title": "Check for special cases", "lines": lines})
        steps.append({"title": "Result", "lines": _pack_lines(res)})
        hex_steps.append({"title": "Check for special cases", "lines": lines})
        hex_steps.append(_hex_final_step(res, False))
        return {"result": res, "steps": steps, "hex_steps": hex_steps}

    hex_steps += _hex_arith_steps(op, da, db)

    # Step 2: unpack
    lines = []
    for name, r, d in (("A", ra, da), ("B", rb, db)):
        ef = int(r["exponent"], 2)
        if d["denormal"]:
            how = f"exponent field {r['exponent']} (denormal) → exponent fixed at −126, significand 0.{r['mantissa'].rstrip('0') or '0'}"
        else:
            how = f"exponent field {r['exponent']} = {ef} → {ef} − 127 = {d['exp']}, significand {_fmt_sig(d['sig'], MANTISSA_BITS)}"
        lines.append(f"{name}: sign {r['sign']} ({_sgn(d['sign'])}), {how}")
        lines.append(f"{name} = {_sgn(d['sign'])}{_fmt_sig(d['sig'], MANTISSA_BITS)} × 2^{d['exp']}")
    steps.append({"title": "Unpack sign, exponent and significand", "lines": lines})

    if op == "add":
        # X is the operand with the larger exponent, Y is shifted to match it
        if da["exp"] >= db["exp"]:
            X, Y, nx, ny = da, db, "A", "B"
        else:
            X, Y, nx, ny = db, da, "B", "A"
        d_shift = X["exp"] - Y["exp"]
        fb = MANTISSA_BITS + d_shift
        xi, yi = X["sig"] << d_shift, Y["sig"]

        lines = [f"Exponent of A = {da['exp']}, exponent of B = {db['exp']}."]
        if d_shift == 0:
            lines.append("The exponents are equal, so no shifting is needed.")
        else:
            lines.append(f"The larger exponent is {X['exp']} (operand {nx}). Shift operand {ny}'s "
                         f"significand right by {d_shift} bit(s) so both use 2^{X['exp']}.")
        lines.append(f"{nx}: {_fmt_sig(xi, fb)} × 2^{X['exp']}")
        lines.append(f"{ny}: {_fmt_sig(yi, fb)} × 2^{X['exp']}")
        steps.append({"title": "Align the exponents", "lines": lines})

        fx, fy = _fmt_sig(xi, fb), _fmt_sig(yi, fb)
        if X["sign"] == Y["sign"]:
            total, sign = xi + yi, X["sign"]
            lines = [f"The signs are the same, so add the magnitudes: {fx} + {fy} = {_fmt_sig(total, fb)}",
                     f"The result sign is {_sgn(sign)}."]
            title = "Add the significands"
        else:
            if xi >= yi:
                total, sign = xi - yi, X["sign"]
                lines = [f"The signs differ, so subtract the smaller magnitude from the larger: "
                         f"{fx} − {fy} = {_fmt_sig(total, fb)}"]
            else:
                total, sign = yi - xi, Y["sign"]
                lines = [f"The signs differ, so subtract the smaller magnitude from the larger: "
                         f"{fy} − {fx} = {_fmt_sig(total, fb)}"]
            lines.append(f"The result takes the sign of the larger magnitude ({_sgn(sign)}).")
            title = "Subtract the significands (signs differ)"
        steps.append({"title": title, "lines": lines})

        if total == 0:
            sign = 1 if mode == "down" else 0
            res = _zero(sign)
            res["decimal"] = _decimal_string(res)
            steps.append({"title": "Normalize and round",
                          "lines": ["The magnitudes cancel exactly, so the result is zero "
                                    "(+0, or −0 when rounding down)."]})
            steps.append({"title": "Pack the result", "lines": _pack_lines(res)})
            hex_steps.append({"title": "Exact cancellation",
                              "lines": ["The operands cancel exactly, so the result is +0 "
                                        "(or −0 when rounding down)."]})
            hex_steps.append(_hex_final_step(res, False))
            return {"result": res, "steps": steps, "hex_steps": hex_steps}
        shift = total.bit_length() - 1 - fb
        exp_unrounded = X["exp"] + shift
        bits = format(total, "b")
        normalized = _squeeze(bits[0] + "." + (bits[1:].rstrip("0") or "0"))
        lines = [f"Sum = {_fmt_sig(total, fb)} × 2^{X['exp']}"]
        if shift > 0:
            lines.append(f"The sum is 2 or more, so shift right {shift} bit(s) and add {shift} to the exponent.")
        elif shift < 0:
            lines.append(f"The leading 1 moved {-shift} place(s) to the right, so shift left {-shift} bit(s) "
                         f"and subtract {-shift} from the exponent.")
        else:
            lines.append("The sum is already in 1.xxx form, so the exponent stays the same.")
        lines.append(f"Normalized (before rounding) = {_sgn(sign)}{normalized} × 2^{exp_unrounded}")
        steps.append({"title": "Normalize", "lines": lines})

        exact = Fraction(total, 1 << fb) * Fraction(2) ** X["exp"]

    else:  # multiplication
        sign = da["sign"] ^ db["sign"]
        steps.append({"title": "Multiply the signs",
                      "lines": [f"{da['sign']} ⊕ {db['sign']} = {sign} ({'negative' if sign else 'positive'})."]})

        e_sum = da["exp"] + db["exp"]
        steps.append({"title": "Add the exponents",
                      "lines": [f"{da['exp']} + {db['exp']} = {e_sum}",
                                f"In biased form: ({da['exp']} + 127) + ({db['exp']} + 127) − 127 = {e_sum + BIAS}"]})

        product = da["sig"] * db["sig"]
        fb = 2 * MANTISSA_BITS
        steps.append({"title": "Multiply the significands",
                      "lines": [f"{_fmt_sig(da['sig'], MANTISSA_BITS)} × {_fmt_sig(db['sig'], MANTISSA_BITS)} "
                                f"= {_fmt_sig(product, fb)}"]})

        shift = product.bit_length() - 1 - fb
        exp_unrounded = e_sum + shift
        bits = format(product, "b")
        normalized = _squeeze(bits[0] + "." + (bits[1:].rstrip("0") or "0"))
        lines = [f"Product = {_fmt_sig(product, fb)} × 2^{e_sum}"]
        if shift > 0:
            lines.append(f"The product is 2 or more, so shift right {shift} bit(s) and add {shift} to the exponent.")
        elif shift < 0:
            lines.append(f"The leading 1 moved {-shift} place(s) to the right, so shift left {-shift} bit(s) "
                         f"and subtract {-shift} from the exponent.")
        else:
            lines.append("The product is already in 1.xxx form, so the exponent stays the same.")
        lines.append(f"Normalized (before rounding) = {_sgn(sign)}{normalized} × 2^{exp_unrounded}")
        steps.append({"title": "Normalize", "lines": lines})

        exact = Fraction(product, 1 << fb) * Fraction(2) ** e_sum

    res, info = _round_pack(sign, exact, mode)
    res["decimal"] = _decimal_string(res)
    steps.append({"title": "Round", "lines": _round_lines(sign, info, mode)})
    steps.append({"title": "Pack the result", "lines": _pack_lines(res)})
    hex_steps.append({"title": "Round to 24 significant bits", "lines": _hex_round_lines(sign, info, mode)})
    hex_steps.append({"title": "Pack the fields into 8 hexadecimal digits", "lines": _hex_pack_lines(res)})
    hex_steps.append(_hex_final_step(res, info["rem"] != 0 or info["overflow"]))
    return {"result": res, "steps": steps, "hex_steps": hex_steps}
@app.route("/")
def home():
    return redirect(url_for("convertion"))

@app.route("/convertion")
def convertion():
    deci_in = request.args.get("deci_in", "")
    con_outcome = None
    convert_error = None
    if "deci_in" in request.args:
        try:
            con_outcome = decimal_to_binary32(deci_in)
        except ConversionError as err: 
            convert_error = {"error": str(err)}

    return render_template(
        "index.html", 
        active_page="convertion",
        deci_in=deci_in,
        con_outcome=con_outcome,
        convert_error=convert_error
        )

@app.route("/rounding")
def rounding():
    number = request.args.get("number", "")
    sig = request.args.get("sig", "")
    fmt = "binary" if request.args.get("fmt") == "binary" else "decimal"

    round_outcome = None
    round_error = None

    if "number" in request.args or "sig" in request.args:
        try:
            round_outcome = compute_rounding(number, sig, fmt)
        except RoundingError as err:
            round_error = str(err)

    return render_template(
        "index.html",
        active_page="rounding",
        round_number=number, round_sig=sig, round_fmt=fmt,
        round_outcome=round_outcome,
        round_error=round_error,
    )

@app.route("/arithmetic")
def arithmetic():
    a = request.args.get("a", "")
    b = request.args.get("b", "")
    op = request.args.get("op", "add")
    method = request.args.get("method", "nearest")
    fmt = request.args.get("fmt", "decimal")
    if op not in ("add", "mul"):
        op = "add"
    if method not in ROUNDING_MODES:
        method = "nearest"

    outcome = None
    arith_error = None

    if "a" in request.args or "b" in request.args:
        try:
            outcome = compute_arithmetic(a, b, op, method, fmt)
        except ConversionError as err:
            arith_error = str(err)

    return render_template(
        "index.html",
        active_page="arithmetic",
        a=a, b=b, op=op, method=method,
        outcome=outcome,
        arith_error=arith_error,
    )


if __name__ == "__main__":
    app.run(debug=True)
