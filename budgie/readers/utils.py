"""Money parsing for bank and credit-card exports."""
import re
import unicodedata
from decimal import Decimal
from typing import Optional

_SPACING = re.compile(r"[\s'\u2019]")  # whitespace (incl. no-break spaces) and apostrophe thousands (CH style)
_DIGITS_AND_SEPARATORS = re.compile(r"[\d.,]+")
_NUMBER = re.compile(r"\d+(?:\.\d+)?|\.\d+")


def _normalise(text: str, decimal: Optional[str], thousands: Optional[str]) -> Optional[str]:
    """Rewrite ``text`` as a plain ``123456.78`` string, or return ``None`` if the grouping is invalid.

    Parameters
    ----------
    text : str
        Digits with optional separators, no sign.
    decimal : str or None
        The decimal separator present in ``text`` (``None`` when there is no fraction).
    thousands : str or None
        The thousands separator, which must group the integer part as ``1-3`` digits
        followed by groups of exactly three.

    Returns
    -------
    str or None
        The normalised number text, or ``None`` when ``text`` is not a valid number
        under those separators.
    """
    integer, fraction = text, ""
    if decimal and decimal in text:
        if text.count(decimal) != 1:
            return None
        integer, fraction = text.split(decimal)
    if thousands and thousands in integer:
        if not re.fullmatch(rf"\d{{1,3}}(?:{re.escape(thousands)}\d{{3}})+", integer):
            return None
        integer = integer.replace(thousands, "")
    number = f"{integer}.{fraction}" if fraction else integer
    return number if _NUMBER.fullmatch(number) else None


def parse_money(value: str, *, decimal: Optional[str] = None) -> Decimal:
    """Parse a money cell into a signed ``Decimal``.

    Understood: currency symbols (``$ € £ ¥``), spaces and apostrophes as thousands
    separators, accounting parentheses ``(12.34)``, a leading or trailing minus and a ``+`` sign.
    ``CR`` / ``DR`` direction markers are not supported yet and raise like any other letters.

    Parameters
    ----------
    value : str
        The raw cell. A blank cell returns ``Decimal(0)``.
    decimal : {".", ","}, optional
        The file's decimal separator. When given, parsing is fully deterministic and the other
        character is the thousands separator, so ``"1.234,56"`` needs ``decimal=","``. When
        omitted, the separator is inferred per cell:

        * both present: the last one is the decimal separator, but ``1.234,56`` (comma last) is
          rejected as ambiguous, so European files must say ``decimal=","``;
        * a lone comma followed by exactly three digits, after one to three leading digits that do not
          start with ``0`` (``1,234``), is a thousands separator, the North American reading;
        * any other lone comma (``1234,56``, ``12,5``, ``0,123``) is a decimal comma;
        * repeated commas (``1,234,567``) are thousands separators;
        * a lone dot is a decimal point; repeated dots are rejected.

    Returns
    -------
    Decimal
        The signed amount, exactly as written (no rounding).

    Raises
    ------
    ValueError
        If the cell is not a number, has conflicting sign markers (``(-5)``), or has
        invalid thousands grouping. The message quotes the original cell.
    """
    original = value
    text = value.strip()
    if not text:
        return Decimal(0)
    if decimal not in (None, ".", ","):
        raise ValueError(f"decimal must be '.', ',' or None, not {decimal!r}")

    def fail(reason: str = "") -> ValueError:
        return ValueError(f"Cannot parse money: {original!r}" + (f" ({reason})" if reason else ""))

    negatives = 0

    text = "".join(ch for ch in text if unicodedata.category(ch) != "Sc")  # currency symbols
    text = _SPACING.sub("", text)

    if text.startswith("(") and text.endswith(")"):
        text, negatives = text[1:-1], negatives + 1
    if text[:1] in ("-", "\u2212"):
        text, negatives = text[1:], negatives + 1
    elif text[-1:] in ("-", "\u2212"):
        text, negatives = text[:-1], negatives + 1
    text = text.removeprefix("+").removesuffix("+")

    if negatives > 1:
        raise fail("conflicting sign markers")
    if not _DIGITS_AND_SEPARATORS.fullmatch(text):
        raise fail()

    dec: Optional[str]
    thou: Optional[str]
    if decimal is not None:
        dec, thou = decimal, ("," if decimal == "." else ".")
    elif "." in text and "," in text:
        if text.rindex(".") < text.rindex(","):
            raise fail("ambiguous separators; pass decimal=',' for European numbers")
        dec, thou = ".", ","
    elif "," in text:
        head, _, tail = text.partition(",")
        repeated = text.count(",") > 1
        thousands_style = repeated or (len(tail) == 3 and 1 <= len(head) <= 3 and head[0] != "0")
        dec, thou = (None, ",") if thousands_style else (",", None)
        if dec == ",":
            text = text.replace(",", ".")
            dec = "."
    elif text.count(".") > 1:
        raise fail("repeated decimal points")
    else:
        dec, thou = ".", None

    number = _normalise(text, dec, thou)
    if number is None:
        raise fail("invalid digit grouping")

    result = Decimal(number)
    return -result if negatives else result
