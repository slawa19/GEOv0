from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import func, or_, select

from app.db.models.debt import Debt
from app.db.models.equivalent import Equivalent
from app.db.models.participant import Participant
from app.db.models.trustline import TrustLine
from app.core import viz_rules
from app.core.net_balance_utils import atoms_to_net_sign, net_decimal_to_atoms
from app.utils.money import to_money_str


@dataclass
class VizPatchHelper:
    """Best-effort incremental viz_* calculator for real-mode SSE patches.

    The rules are `viz_rules`, as in SnapshotBuilder; this avoids full snapshot rebuilds.
    Quantiles are cached and refreshed periodically; node patches are computed
    on-demand for affected participants.
    """

    equivalent_code: str
    equivalent_id: uuid.UUID
    precision: int
    refresh_every_ticks: int = 10

    _mags_sorted: list[int] = field(default_factory=list)
    _debt_mags_sorted: list[int] = field(default_factory=list)
    _limit_q33: float | None = None
    _limit_q66: float | None = None
    _last_refresh_tick: int = -(10**9)

    @classmethod
    async def create(
        cls,
        session,
        *,
        equivalent_code: str,
        refresh_every_ticks: int = 10,
    ) -> "VizPatchHelper":
        eq_code = str(equivalent_code or "").strip().upper()
        eq = (
            await session.execute(select(Equivalent).where(Equivalent.code == eq_code))
        ).scalar_one_or_none()
        if eq is None:
            raise ValueError(f"Equivalent {eq_code} not found")
        precision = int(
            2 if getattr(eq, "precision", None) is None else eq.precision
        )  # 024 T2416.1
        r = int(refresh_every_ticks or 0)
        if r <= 0:
            r = 10
        return cls(
            equivalent_code=eq_code,
            equivalent_id=eq.id,
            precision=precision,
            refresh_every_ticks=r,
        )

    async def maybe_refresh_quantiles(
        self, session, *, tick_index: int, participant_ids: list[uuid.UUID]
    ) -> None:
        if not participant_ids:
            return
        if tick_index - self._last_refresh_tick < self.refresh_every_ticks:
            return

        precision = int(self.precision)

        debt_rows = (
            await session.execute(
                select(
                    Debt.creditor_id,
                    Debt.debtor_id,
                    func.coalesce(func.sum(Debt.amount), 0).label("amount"),
                )
                .where(
                    Debt.equivalent_id == self.equivalent_id,
                    Debt.creditor_id.in_(participant_ids),
                    Debt.debtor_id.in_(participant_ids),
                )
                .group_by(Debt.creditor_id, Debt.debtor_id)
            )
        ).all()

        credit_sum: dict[uuid.UUID, Decimal] = {}
        debit_sum: dict[uuid.UUID, Decimal] = {}
        for r in debt_rows:
            amt = r.amount or Decimal("0")
            if amt <= 0:
                continue
            credit_sum[r.creditor_id] = (
                credit_sum.get(r.creditor_id, Decimal("0")) + amt
            )
            debit_sum[r.debtor_id] = debit_sum.get(r.debtor_id, Decimal("0")) + amt

        mags: list[int] = []
        debt_mags: list[int] = []
        for pid in participant_ids:
            net = credit_sum.get(pid, Decimal("0")) - debit_sum.get(pid, Decimal("0"))
            atoms = net_decimal_to_atoms(net, precision=precision)
            mag = abs(atoms)
            mags.append(mag)
            if atoms < 0:
                debt_mags.append(mag)

        self._mags_sorted = sorted(mags)
        self._debt_mags_sorted = sorted(debt_mags)

        limit_rows = (
            await session.execute(
                select(TrustLine.limit)
                .where(
                    TrustLine.equivalent_id == self.equivalent_id,
                    TrustLine.from_participant_id.in_(participant_ids),
                    TrustLine.to_participant_id.in_(participant_ids),
                    # LIVE rows only (migration 019): limits of closed incarnations must
                    # not skew the width quantiles.
                    TrustLine.status != "closed",
                )
                .execution_options(populate_existing=True)
            )
        ).all()
        limits = sorted(
            [float((r[0] or Decimal("0"))) for r in limit_rows if r[0] is not None]
        )

        self._limit_q33 = viz_rules.quantile(limits, 0.33) if limits else None
        self._limit_q66 = viz_rules.quantile(limits, 0.66) if limits else None

        self._last_refresh_tick = int(tick_index)

    def edge_viz(
        self, *, status: str | None, used: Decimal, limit: Decimal
    ) -> dict[str, str]:
        return {
            "viz_alpha_key": viz_rules.link_alpha_key(
                str(status or "").strip().lower() or None, used=used, limit=limit
            ),
            "viz_width_key": viz_rules.link_width_key(
                float(limit), q33=self._limit_q33, q66=self._limit_q66
            ),
        }

    async def compute_node_patches(
        self,
        session,
        *,
        pid_to_participant: dict[str, Participant],
        pids: Iterable[str],
    ) -> list[dict[str, Any]]:
        pid_list = [str(pid).strip() for pid in pids if str(pid).strip()]
        if not pid_list:
            return []

        part_ids = [
            pid_to_participant[pid].id for pid in pid_list if pid in pid_to_participant
        ]
        if not part_ids:
            return []

        # 054-A-3: both roles come from ONE statement, so from one snapshot under READ COMMITTED (as the balance
        # summary, `BalanceService`). Two SELECTs - credit, then debit - let a payment commit between them, and the
        # node patch published a net the database never held.
        wanted = set(part_ids)
        debt_rows = (
            await session.execute(
                select(Debt.creditor_id, Debt.debtor_id, Debt.amount).where(
                    Debt.equivalent_id == self.equivalent_id,
                    or_(Debt.creditor_id.in_(part_ids), Debt.debtor_id.in_(part_ids)),
                )
            )
        ).all()

        credit_sum: dict[Any, Decimal] = {}
        debit_sum: dict[Any, Decimal] = {}
        for r in debt_rows:
            amount = r.amount or Decimal("0")
            if r.creditor_id in wanted:
                credit_sum[r.creditor_id] = (
                    credit_sum.get(r.creditor_id, Decimal("0")) + amount
                )
            if r.debtor_id in wanted:
                debit_sum[r.debtor_id] = (
                    debit_sum.get(r.debtor_id, Decimal("0")) + amount
                )

        precision = int(self.precision)

        def _to_money_str(v: Decimal) -> str:
            # 012 / T1207: third copy of the same floor-by-precision renderer.  Node patches
            # and the snapshot report the same `net_balance`, so they must agree byte for
            # byte; `to_money_str` is the single form.
            return to_money_str(v, precision)

        out: list[dict[str, Any]] = []
        for pid in pid_list:
            p = pid_to_participant.get(pid)
            if p is None:
                continue

            net = credit_sum.get(p.id, Decimal("0")) - debit_sum.get(p.id, Decimal("0"))
            # 012 / T1210 finding 6: one net, two encodings in one payload - `net_balance`
            # (the amount) and `net_balance_atoms`/`net_sign` (the quantised integer that
            # `viz_color_key` and `viz_size` are read from).  They may differ in RESOLUTION,
            # never in SIGN or in whether the balance exists; see `net_decimal_to_atoms` and
            # tests/integration/test_p012_t1210_net_balance_agrees_with_its_atoms.py.
            atoms = net_decimal_to_atoms(net, precision=precision)
            net_sign: int = atoms_to_net_sign(atoms)
            width, height = viz_rules.node_size_wh(
                atoms_abs=abs(atoms), mags_sorted=self._mags_sorted, type_key=p.type
            )

            out.append(
                {
                    "id": pid,
                    "net_balance_atoms": str(abs(atoms)),
                    "net_sign": net_sign,
                    "net_balance": _to_money_str(net),
                    "viz_color_key": viz_rules.node_color_key(
                        atoms=atoms,
                        status_key=p.status,
                        type_key=p.type,
                        debt_mags_sorted=self._debt_mags_sorted,
                    ),
                    "viz_shape_key": viz_rules.node_shape_key(p.type),
                    "viz_size": {"w": width, "h": height},
                }
            )

        return out
