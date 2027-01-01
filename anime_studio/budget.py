"""Per-film Flow credit ledger and automatic hero -> base downgrade policy."""
from __future__ import annotations

from dataclasses import dataclass

from .gflow import BudgetExhausted
from .schema import BudgetConfig
from .state import StateStore

MIN_PAID_FALLBACK_CREDITS = 5


@dataclass
class ShotModelChoice:
    model: str
    max_credits: int
    is_hero_tier: bool
    downgraded_reason: str | None = None


class BudgetLedger:
    """Tracks credit cap enforcement for one film run."""

    def __init__(self, config: BudgetConfig, state: StateStore) -> None:
        self.config = config
        self.state = state
        if not self.state.meta.get("credits_cap"):
            self.state.meta["credits_cap"] = config.max_credits

    @property
    def cap(self) -> int:
        return max(0, int(self.config.max_credits))

    @property
    def spent(self) -> int:
        return max(0, int(self.state.meta.get("credits_spent") or 0))

    @property
    def remaining(self) -> int:
        return max(0, self.cap - self.spent)

    def choose_model(self, *, hero: bool, base_model: str | None = None) -> ShotModelChoice:
        base = base_model or self.config.base_model
        if not hero:
            return ShotModelChoice(model=base, max_credits=0, is_hero_tier=False)
        rem = self.remaining
        if rem <= 0:
            return ShotModelChoice(
                model=base,
                max_credits=0,
                is_hero_tier=False,
                downgraded_reason="film_budget_exhausted",
            )
        shot_cap = min(rem, max(1, int(self.config.max_hero_shot_credits)))
        return ShotModelChoice(
            model=self.config.hero_model,
            max_credits=shot_cap,
            is_hero_tier=True,
        )

    def choose_paid_fallback(self, *, reason: str = "lp_unavailable") -> ShotModelChoice:
        rem = self.remaining
        if rem < MIN_PAID_FALLBACK_CREDITS:
            raise BudgetExhausted(
                f"Film credit budget exhausted (remaining={rem} < {MIN_PAID_FALLBACK_CREDITS}) "
                f"before fallback to {self.config.fallback_model}"
            )
        return ShotModelChoice(
            model=self.config.fallback_model,
            max_credits=min(10, rem),
            is_hero_tier=False,
            downgraded_reason=reason,
        )

    def record_spend(
        self,
        *,
        credits_before: int | None,
        credits_after: int | None,
        fallback_delta: int = 0,
    ) -> int:
        delta = 0
        if credits_before is not None and credits_after is not None:
            delta = max(0, int(credits_before) - int(credits_after))
        elif fallback_delta > 0:
            delta = int(fallback_delta)
        if delta > 0:
            self.state.add_credits(delta, flush=True)
        return delta


def read_credits_balance(gflow) -> int | None:
    try:
        res = gflow.get_credits()
        val = res.get("credits")
        if val is None:
            return None
        return int(val)
    except Exception:
        return None
