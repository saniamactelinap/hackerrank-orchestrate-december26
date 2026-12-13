"""Deterministic budget allocation engine supporting divisible and indivisible modes."""

from __future__ import annotations

import collections
from decimal import Decimal

from code.schemas import (
    AllocationItem,
    CandidateEvaluation,
    MarketingRequest,
    ObjectiveType,
    SecondaryOperator,
)


def _secondary_margin(c: CandidateEvaluation) -> Decimal:
    if c.secondary.value is None:
        return Decimal("-1e9")
    if c.secondary.operator == SecondaryOperator.LTE:
        return c.secondary.limit - c.secondary.value
    return c.secondary.value - c.secondary.limit


def _sort_key(c: CandidateEvaluation, objective: ObjectiveType) -> tuple:
    """Deterministic ranking key (smaller tuple = higher priority)."""
    eff = c.primary.efficiency_per_dollar
    if objective == ObjectiveType.COST_PER_OUTCOME:
        # Lower cost per outcome == higher outcomes per dollar
        primary_rank = -(eff if eff is not None else Decimal("-1e9"))
    elif objective == ObjectiveType.NET_VALUE:
        # Higher net value per ad dollar
        primary_rank = -(eff if eff is not None else Decimal("-1e9"))
    else:
        # MAX_CONFIRMED_OUTCOMES: if indivisible quote, maximize absolute outcomes; else outcomes/dollar
        if c.reservation_quote is not None and c.reservation_quote.is_indivisible:
            val = Decimal(c.primary.value or 0)
            primary_rank = -val
        else:
            primary_rank = -(eff if eff is not None else Decimal("-1e9"))

    return (
        primary_rank,
        -_secondary_margin(c),
        -(c.qualifying_outcomes or 0),
        c.scope_id,
        c.ad_id,
    )


def _is_mutually_exclusive(
    request: MarketingRequest, fundable: list[CandidateEvaluation]
) -> bool:
    if any(c.reservation_quote is not None and c.reservation_quote.is_indivisible for c in fundable):
        return True
    q_low = request.question.lower()
    return (
        "use at most one" in q_low
        or "full-budget alternatives" in q_low
        or "no partial placement" in q_low
    )


def optimize_allocations(
    request: MarketingRequest, candidates: list[CandidateEvaluation]
) -> tuple[tuple[AllocationItem, ...], Decimal]:
    """Allocate remaining budget across passing eligible candidates with exact reconciliation."""
    budget = request.budget_usd
    if budget <= 0:
        return (), budget

    fundable = [c for c in candidates if c.can_fund]
    if not fundable:
        return (), budget

    if _is_mutually_exclusive(request, fundable):
        feasible: list[CandidateEvaluation] = []
        for c in fundable:
            if c.reservation_quote is not None:
                price = c.reservation_quote.price_usd
            else:
                price = budget
            scope_cap = c.scope_cap_usd if c.scope_cap_usd is not None else Decimal("Infinity")
            ad_cap = (
                c.effective_ad_cap_usd
                if c.effective_ad_cap_usd is not None
                else Decimal("Infinity")
            )
            if price > 0 and price <= budget and price <= scope_cap and price <= ad_cap:
                feasible.append(c)
        if not feasible:
            return (), budget

        if request.objective in (ObjectiveType.NET_VALUE, ObjectiveType.MAX_CONFIRMED_OUTCOMES):
            feasible.sort(
                key=lambda c: (
                    -(Decimal(str(c.primary.value or 0))),
                    -(c.primary.efficiency_per_dollar or Decimal("0")),
                    -_secondary_margin(c),
                    c.scope_id,
                    c.ad_id,
                )
            )
        else:
            feasible.sort(key=lambda c: _sort_key(c, request.objective))

        winner = feasible[0]
        alloc_amt = (
            winner.reservation_quote.price_usd
            if winner.reservation_quote is not None
            else min(
                budget,
                winner.scope_cap_usd or budget,
                winner.effective_ad_cap_usd or budget,
            )
        )
        alloc_item = AllocationItem(
            ad_variant_id=winner.ad_id,
            scope_id=winner.scope_id,
            allocation_usd=alloc_amt,
        )
        return (alloc_item,), budget - alloc_amt

    # Standard divisible greedy allocation respecting shared scope caps and ad limits
    ranked = sorted(fundable, key=lambda c: _sort_key(c, request.objective))
    remaining_budget = budget
    scope_remaining: dict[str, Decimal] = {}
    for c in ranked:
        if c.scope_id not in scope_remaining and c.scope_cap_usd is not None:
            scope_remaining[c.scope_id] = c.scope_cap_usd

    allocations: list[AllocationItem] = []
    used_scope_ad: dict[tuple[str, str], Decimal] = collections.defaultdict(Decimal)

    for c in ranked:
        if remaining_budget <= 0:
            break
        s_rem = scope_remaining.get(c.scope_id, Decimal("0"))
        if s_rem <= 0:
            continue
        ad_cap = (
            c.effective_ad_cap_usd
            if c.effective_ad_cap_usd is not None
            else Decimal("Infinity")
        )
        ad_rem = ad_cap - used_scope_ad[(c.scope_id, c.ad_id)]
        if ad_rem <= 0:
            continue

        amt = min(remaining_budget, s_rem, ad_rem)
        if amt <= 0:
            continue

        allocations.append(
            AllocationItem(
                ad_variant_id=c.ad_id,
                scope_id=c.scope_id,
                allocation_usd=amt,
            )
        )
        remaining_budget -= amt
        scope_remaining[c.scope_id] = s_rem - amt
        used_scope_ad[(c.scope_id, c.ad_id)] += amt

    return tuple(allocations), remaining_budget
