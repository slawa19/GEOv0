"""The one money-string renderer, and the neutral home it needs.

012/`T1202`. `T1207` put this in `app/core/simulator/net_balance_utils.py` - a leaf module that
imports nothing but `decimal`. The module is a leaf; **its package is not**:
`app/core/simulator/__init__.py` eagerly imports `.runtime`, which reaches `runtime_impl` ->
`artifacts` -> `storage` -> `app.db.session`. So importing that leaf from `app/core/balance/` or
`app/core/payments/` drags the whole simulator runtime into a balance request.

That made the spec's `## Optimal` - "the work is to make this form COMMON" - literally
unexecutable: the money core could not reach the only renderer, and copying it would have made a
fifth and sixth copy of the thing `T1207` exists to unify. The form needed a neutral home first,
and this is it. `app/utils/` imports no application package.

`edge_patch_builder.to_money_str` is kept as a re-export: that is the name T1201 published.
Since 060 the integer conversion lives in `app/core/net_balance_utils.py`, outside the simulator.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_DOWN, localcontext

__all__ = ["to_money_str"]


def to_money_str(value: Decimal, precision: int) -> str:
    """Render a money value as a plain decimal string that never loses it.

    THE RULE: at least `precision` fraction digits, and never fewer digits than the value
    actually needs.  Exponent notation is impossible by construction.  A non-finite
    `Decimal` raises `ValueError` rather than rendering an invented `"0"` - see the note at
    the check below.

    WHY NOT A PLAIN `quantize(..., ROUND_DOWN)` (012 / `RT-012-2`).  That is what every money
    producer in `app/core/simulator/` did, and `Equivalent.precision` is a DISPLAY parameter,
    not the ledger's quantum: the door accepts, and `Numeric(20, 8)` faithfully stores, values
    finer than `precision`.  The shipped `HOUR` has `precision: 1`, so a real, committed,
    stored debt of `0.05 HOUR` was floored to `"0.0"` -- the obligation exists and the graph
    says it does not, in the one direction nobody audits.  Rejecting `0.05` at the door instead
    was considered and deliberately rejected: precision is editable by an admin, so it would
    retroactively invalidate rows that are already in the ledger.

    CORRECTION 2026-10-04 (028 `F-028-23`, `F-028-26`, owner В-4): `HOUR` has precision 2 (the legacy
    `seeds/equivalents.json` said 1), and precision IS now the accounting step - the doors refuse an
    amount finer than it and the admin cannot lower it under stored data. This renderer still never
    erases: a stored non-multiple (written before 028) is shown, not floored.

    So `precision` keeps its job of setting the MINIMUM number of digits shown -- a
    precision-2 equivalent still renders `0.05` as `"0.05"` and zero as `"0.00"`, byte for
    byte as before -- and loses only its power to erase what does not divide by it.

    It also fixes the producers that used bare `str(Decimal)` and put literal `1E-8` (and, from
    a scenario-supplied `"1e3"`, literal `1E+3`) on the wire.

    WHERE THIS LIVES AND WHY (012 / `T1207`).  `T1201` put this function in
    `edge_patch_builder.py`, which imports `viz_patch_helper`; `viz_patch_helper` is one of the
    producers that has to call it, so leaving it there would have forced an import cycle.  This
    module is the leaf the simulator's other money-representation helper
    (`net_decimal_to_atoms`) already lives in and imports nothing but `decimal`, so every
    producer can reach it.  `edge_patch_builder.to_money_str` is kept as a re-export because
    that is the name `T1201` published.
    """

    try:
        precision = int(precision)
    except (TypeError, ValueError):
        precision = 2
    if precision < 0:
        precision = 0

    if not isinstance(value, Decimal):
        # `str()` first: going through `float` here would reintroduce, in the renderer, the
        # binary rounding this whole change exists to remove.
        try:
            value = Decimal(str(value))
        except (InvalidOperation, ValueError, TypeError):
            return "0"
    if not value.is_finite():
        # T1210 finding 13, second half.  This used to return "0" - a number the ledger does
        # not hold, invented at the render layer, which is the one place money strings are
        # supposed to be faithful.  `NaN`/`Infinity` cannot arrive here from honest state:
        # the door refuses non-finite input, `Numeric` arithmetic over finites stays finite,
        # and the simulator's inject path gates on `is_storable_money` (False for these)
        # before rendering.  So a non-finite value IS corrupt state, and the renderer's job
        # is to be loud about it, not to print a plausible zero over it.  (The unparseable-
        # input fallback above still answers "0" - that is a typing accident, not a ledger
        # value, and its callers rely on it; recorded, deliberately unchanged.)
        raise ValueError(f"non-finite money value cannot be rendered: {value!r}")

    quantum = Decimal(1).scaleb(-precision)
    # `quantize` obeys the ambient context's `prec`, and the default 28 is narrower than the
    # padded coefficient can get: 12 integer digits (the door's magnitude bound) plus
    # `precision: 18` (the widest `Equivalent.precision` admits) is 30.  Under the default
    # context, `to_money_str(Decimal("999999999999.12345678"), 18)` raised `InvalidOperation`
    # inside the `try` and fell through to the show-all branch - 8 fraction digits where THE
    # RULE promises at least 18.  The promise must not depend on whichever context happens to
    # be installed, so the operation runs in one sized for the coefficient it produces.
    #
    # CORRECTION (012 / S1, 2026-08-25): `Equivalent.precision` is now 0..8, so "the widest
    # `Equivalent.precision` admits" is 8, not 18, and the widest IN-CANON coefficient is
    # 12 + 8 = 20 - which fits the default `prec` of 28.  The sizing below is kept anyway, and
    # for a reason that does not depend on the canon: `precision` is a plain `int` parameter
    # here and this function knows nothing about `Equivalent`, so it must stay faithful for any
    # caller; and the promise is explicitly about the AMBIENT context, which a caller may have
    # narrowed.  Measured: with this sizing removed, `to_money_str(Decimal("999999999999.5"), 8)`
    # under `prec=19` loses its padding and returns "999999999999.5".  Both corners are pinned
    # by `test_the_minimum_digit_promise_does_not_depend_on_the_ambient_decimal_context`.
    with localcontext() as ctx:
        ctx.prec = max(ctx.prec, max(value.adjusted() + 1, 0) + precision + 2)
        try:
            quantized = value.quantize(quantum, rounding=ROUND_DOWN)
        except InvalidOperation:
            quantized = None

    if quantized is not None and quantized == value:
        return format(quantized, "f")

    # The value carries more than `precision` can express.  Show all of it rather than any
    # of it: `format(..., "f")` is plain-decimal by definition, and the trailing zeros the
    # column pads to scale 8 are noise, not information.
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"
