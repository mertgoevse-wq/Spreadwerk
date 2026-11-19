"""Micro-capital portfolio allocator with spread/depth scoring, Hummingbot inventory skew, and ML gating."""
from math import ceil, floor, isfinite, log1p

from universe import STABLES


def _validated_float(value, label, minimum, maximum):
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{label} muss eine Zahl zwischen {minimum} und {maximum} sein.")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} muss eine Zahl zwischen {minimum} und {maximum} sein.") from exc
    if not isfinite(number) or not minimum <= number <= maximum:
        raise ValueError(f"{label} muss zwischen {minimum} und {maximum} liegen.")
    return number


def _positive_float(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if isfinite(number) and number > 0 else None


def _normalize_symbol(raw):
    if not isinstance(raw, str):
        return ""
    cleaned = raw.strip().upper()
    for suffix in ("-EUR", "/EUR", "_EUR"):
        if cleaned.endswith(suffix):
            cleaned = cleaned[:-4]
            break
    else:
        if cleaned.endswith("EUR") and len(cleaned) > 3:
            cleaned = cleaned[:-3]
    return "" if cleaned in ("", "EUR") else cleaned


def _qualified_symbols(strategy_report):
    if not isinstance(strategy_report, dict):
        return set()
    markets = strategy_report.get("markets")
    if not isinstance(markets, list):
        return set()
    qualified = set()
    for market in markets:
        if isinstance(market, dict) and market.get("qualified") is True:
            base = _normalize_symbol(market.get("symbol", ""))
            if base:
                qualified.add(base)
    return qualified


def _qualification_targets(qualification):
    if not isinstance(qualification, dict):
        return "", set()
    stats = qualification.get("stats") if isinstance(qualification.get("stats"), dict) else {}
    closed_cycles = stats.get("closed_cycles") or 0
    closed_net = stats.get("closed_cycle_net_eur") or 0.0
    advantage = qualification.get("advantage_eur") or 0.0
    if closed_cycles <= 0 or closed_net <= 0 or advantage <= 0:
        return "", set()
    plan = qualification.get("plan") if isinstance(qualification.get("plan"), dict) else {}
    symbol = _normalize_symbol(plan.get("symbol", ""))
    venues = {
        venue
        for venue in (plan.get("buy"), plan.get("seed_venue"))
        if isinstance(venue, str) and venue.strip()
    }
    return symbol, venues


def _extract_holdings_eur(current_balances, mid_by_key, mid_by_symbol):
    venue_holdings = {}
    symbol_holdings = {}
    has_venue_level = False

    def _add_asset(venue, raw_sym, raw_qty):
        sym = _normalize_symbol(raw_sym)
        qty = _positive_float(raw_qty)
        if not sym or sym in STABLES or qty is None:
            return
        mid = mid_by_key.get((venue, sym)) if venue else None
        if mid is None:
            mid = mid_by_symbol.get(sym)
        if mid is None:
            return
        eur_val = qty * mid
        symbol_holdings[sym] = symbol_holdings.get(sym, 0.0) + eur_val
        if venue:
            venue_holdings[(venue, sym)] = venue_holdings.get((venue, sym), 0.0) + eur_val

    if isinstance(current_balances, list):
        for entry in current_balances:
            if not isinstance(entry, dict):
                continue
            venue = entry.get("venue")
            assets = entry.get("assets")
            if isinstance(venue, str) and isinstance(assets, dict):
                has_venue_level = True
                for sym, qty in assets.items():
                    _add_asset(venue, sym, qty)
    elif isinstance(current_balances, dict):
        for key, value in current_balances.items():
            if isinstance(key, tuple) and len(key) == 2 and isinstance(key[0], str):
                has_venue_level = True
                _add_asset(key[0], key[1], value)
            elif isinstance(key, str) and isinstance(value, dict):
                has_venue_level = True
                assets = value.get("assets") if isinstance(value.get("assets"), dict) else value
                for sym, qty in assets.items():
                    if sym == "cash_eur" or sym == "cash":
                        continue
                    _add_asset(key, sym, qty)
            elif isinstance(key, str):
                _add_asset(None, key, value)

    total_holdings_eur = sum(symbol_holdings.values())
    return venue_holdings, symbol_holdings, has_venue_level, total_holdings_eur


def _champion_symbols(champions):
    """Extract normalized active non-stablecoin symbols from a champions payload or summary."""
    if not champions:
        return set()
    symbols = set()

    def _add_entry(raw_sym, entry=None):
        if isinstance(entry, dict) and (entry.get("qualified") is False or entry.get("active") is False):
            return
        text = raw_sym.strip() if isinstance(raw_sym, str) else ""
        if ":" in text:
            text = text.split(":", 1)[1]
        sym = _normalize_symbol(text)
        if sym and sym not in STABLES:
            symbols.add(sym)

    if isinstance(champions, dict):
        if "markets" in champions or "best" in champions or "champions" in champions:
            markets = champions.get("markets")
            if isinstance(markets, dict):
                for raw_sym, entry in markets.items():
                    key_sym = entry.get("symbol") if isinstance(entry, dict) and entry.get("symbol") else raw_sym
                    _add_entry(key_sym, entry)
            elif isinstance(markets, list):
                for entry in markets:
                    if isinstance(entry, dict):
                        _add_entry(entry.get("symbol"), entry)
            best = champions.get("best")
            if isinstance(best, dict):
                _add_entry(best.get("symbol"), best)
        else:
            for raw_sym, entry in champions.items():
                key_sym = entry.get("symbol") if isinstance(entry, dict) and entry.get("symbol") else raw_sym
                _add_entry(key_sym, entry)
    elif isinstance(champions, (list, tuple, set, frozenset)):
        for item in champions:
            if isinstance(item, dict):
                _add_entry(item.get("symbol"), item)
            elif isinstance(item, str):
                _add_entry(item)
    return symbols


def _build_reason(ml_qualified, spread_bps, inventory_adj, champion=False):
    parts = []
    if ml_qualified:
        parts.append("ML-qualifiziert")
    if champion:
        parts.append("Champion")
    if inventory_adj >= 3.0:
        parts.append("Bestand untergewichtet")
    elif inventory_adj <= -3.0:
        parts.append("Bestand übergewichtet")
    if spread_bps <= 15.0:
        parts.append(f"enger Spread ({spread_bps:.1f} Bp.)")
    elif spread_bps <= 40.0:
        parts.append(f"Spread {spread_bps:.1f} Bp.")
    else:
        parts.append(f"breiter Spread ({spread_bps:.1f} Bp.)")
    return " · ".join(parts)


def compute_allocation(
    budget_eur,
    quotes,
    catalog,
    *,
    strategy_report=None,
    qualification=None,
    champions=None,
    max_coin_share=0.40,
    reserve_share=0.20,
    current_balances=None,
) -> dict:
    """Compute a conservative micro-capital EUR allocation across eligible spot markets."""
    budget = round(_validated_float(budget_eur, "Budget (EUR)", 10.0, 100_000.0), 2)
    reserve_ratio = _validated_float(reserve_share, "Reserve-Anteil", 0.05, 0.90)
    max_coin_ratio = _validated_float(max_coin_share, "Maximaler Coin-Anteil", 0.10, 1.0)

    budget_cents = int(round(budget * 100.0))
    reserve_cents = int(round(budget * reserve_ratio * 100.0))
    deployable_cents = max(0, budget_cents - reserve_cents)
    reserve_eur = round(reserve_cents / 100.0, 2)
    deployable_eur = round(deployable_cents / 100.0, 2)
    max_coin_cents = int(floor(budget * max_coin_ratio * 100.0 + 1e-9))

    catalog_map = {}
    catalog_venues = set()
    for entry in catalog or ():
        if not isinstance(entry, dict):
            continue
        venue = entry.get("venue")
        raw_sym = entry.get("symbol")
        norm_sym = _normalize_symbol(raw_sym)
        if isinstance(venue, str) and venue.strip() and norm_sym:
            venue_name = venue.strip()
            catalog_venues.add(venue_name)
            catalog_map[(venue_name, norm_sym)] = entry
            if isinstance(raw_sym, str) and raw_sym:
                catalog_map[(venue_name, raw_sym)] = entry

    parsed_markets = {}
    for quote in quotes or ():
        if not isinstance(quote, dict) or quote.get("stale") is True:
            continue
        venue = quote.get("venue")
        raw_sym = quote.get("symbol")
        norm_sym = _normalize_symbol(raw_sym)
        if not isinstance(venue, str) or not venue.strip() or not norm_sym or norm_sym in STABLES:
            continue
        venue = venue.strip()

        cat = catalog_map.get((venue, norm_sym)) or catalog_map.get((venue, raw_sym))
        if cat is None and venue in catalog_venues:
            continue
        if cat is not None and cat.get("eligible") is False:
            continue

        bid = _positive_float(quote.get("bid"))
        ask = _positive_float(quote.get("ask"))
        bid_size = _positive_float(quote.get("bid_size"))
        ask_size = _positive_float(quote.get("ask_size"))
        if bid is None or ask is None or bid_size is None or ask_size is None or ask < bid:
            continue

        min_quote = _positive_float(cat.get("min_quote") if cat is not None else None)
        if min_quote is None:
            min_quote = _positive_float(quote.get("min_quote"))
        if min_quote is None or min_quote > deployable_eur:
            continue

        pair = (
            (cat.get("pair") if isinstance(cat, dict) else None)
            or quote.get("pair")
            or f"{norm_sym}EUR"
        )
        mid = (bid + ask) / 2.0
        parsed_markets[(venue, norm_sym)] = {
            "symbol": norm_sym,
            "pair": str(pair),
            "venue": venue,
            "bid": bid,
            "ask": ask,
            "mid": mid,
            "bid_size": bid_size,
            "ask_size": ask_size,
            "min_quote_eur": round(min_quote, 4),
            "min_quote_cents": int(ceil(min_quote * 100.0 - 1e-9)),
            "spread_bps": (ask - bid) / mid * 10_000.0,
            "depth_eur": min(bid_size, ask_size) * mid,
        }

    eligible_count = len(parsed_markets)
    qualified_set = _qualified_symbols(strategy_report)
    champion_set = _champion_symbols(champions)
    qual_symbol, qual_venues = _qualification_targets(qualification)

    mid_by_key = {key: item["mid"] for key, item in parsed_markets.items()}
    mid_by_symbol = {}
    for (_, sym), item in parsed_markets.items():
        mid_by_symbol.setdefault(sym, item["mid"])

    venue_holdings, symbol_holdings, has_venue_level, total_holdings_eur = _extract_holdings_eur(
        current_balances, mid_by_key, mid_by_symbol,
    )
    unique_symbols = {item["symbol"] for item in parsed_markets.values()}
    reference_pool = max(deployable_eur, total_holdings_eur)
    target_eur = reference_pool / max(1, min(len(unique_symbols), 5))

    best_by_symbol = {}
    for (venue, sym), item in parsed_markets.items():
        depth_score = 5.0 * log1p(item["depth_eur"])
        spread_penalty = 0.6 * item["spread_bps"]
        min_quote_penalty = 4.0 * (item["min_quote_eur"] / max(deployable_eur, 1.0))
        ml_qualified = sym in qualified_set
        ml_bonus = 25.0 if ml_qualified else 0.0
        is_champion = sym in champion_set
        champion_bonus = 20.0 if is_champion else 0.0
        qual_bonus = 5.0 if (sym == qual_symbol and venue in qual_venues) else 0.0

        inventory_adj = 0.0
        if total_holdings_eur > 0:
            held_symbol_eur = symbol_holdings.get(sym, 0.0)
            coin_skew = max(-1.0, min(2.0, (held_symbol_eur - target_eur) / max(target_eur, 1.0)))
            if has_venue_level:
                held_venue_eur = venue_holdings.get((venue, sym), 0.0)
                venue_skew = max(-1.0, min(2.0, (held_venue_eur - target_eur) / max(target_eur, 1.0)))
                inventory_adj = -10.0 * coin_skew - 5.0 * venue_skew
            else:
                inventory_adj = -15.0 * coin_skew

        score = round(
            50.0 + depth_score - spread_penalty - min_quote_penalty
            + inventory_adj + ml_bonus + champion_bonus + qual_bonus,
            2,
        )
        candidate = {
            **item,
            "spread_bps": round(item["spread_bps"], 2),
            "score": score,
            "ml_qualified": ml_qualified,
            "champion": is_champion,
            "reason": _build_reason(ml_qualified, item["spread_bps"], inventory_adj, champion=is_champion),
        }
        prior = best_by_symbol.get(sym)
        if prior is None or (
            (-candidate["score"], candidate["spread_bps"], candidate["min_quote_eur"], candidate["venue"])
            < (-prior["score"], prior["spread_bps"], prior["min_quote_eur"], prior["venue"])
        ):
            best_by_symbol[sym] = candidate

    ranked = sorted(
        best_by_symbol.values(),
        key=lambda c: (-c["score"], c["spread_bps"], c["min_quote_eur"], c["symbol"], c["venue"]),
    )
    allocatable = [
        cand for cand in ranked
        if cand["min_quote_cents"] <= min(max_coin_cents, deployable_cents)
    ]

    max_positions = max(5, int(ceil(deployable_cents / max(1, max_coin_cents))) + 2)
    chosen = list(allocatable[:max_positions])
    while chosen and sum(cand["min_quote_cents"] for cand in chosen) > deployable_cents:
        chosen.pop()

    allocated_by_idx = {}
    while chosen:
        min_score = min(cand["score"] for cand in chosen)
        shift = 1.0 - min_score if min_score <= 0 else 0.0
        weights = [max(cand["score"] + shift, 1.0) for cand in chosen]
        alloc = [0] * len(chosen)
        remaining = deployable_cents

        while remaining > 0:
            active = [idx for idx in range(len(chosen)) if alloc[idx] < max_coin_cents]
            if not active:
                break
            total_weight = sum(weights[idx] for idx in active)
            step_given = 0
            remainders = []
            for idx in active:
                headroom = max_coin_cents - alloc[idx]
                raw_share = remaining * (weights[idx] / total_weight)
                whole = min(headroom, int(floor(raw_share)))
                alloc[idx] += whole
                step_given += whole
                if alloc[idx] < max_coin_cents:
                    remainders.append((raw_share - whole, chosen[idx]["score"], -idx, idx))
            remaining -= step_given
            if remaining > 0 and remainders:
                remainders.sort(reverse=True)
                progressed = False
                for _, _, _, idx in remainders:
                    if remaining <= 0:
                        break
                    if alloc[idx] < max_coin_cents:
                        alloc[idx] += 1
                        remaining -= 1
                        progressed = True
                if not progressed:
                    break
            elif step_given == 0:
                break

        below_min = [idx for idx, cand in enumerate(chosen) if 0 < alloc[idx] < cand["min_quote_cents"]]
        if not below_min:
            allocated_by_idx = {idx: alloc[idx] for idx in range(len(chosen)) if alloc[idx] >= chosen[idx]["min_quote_cents"]}
            break
        chosen.pop(max(below_min))

    allocations = []
    allocated_cents = 0
    for idx, cand in enumerate(chosen):
        cents = allocated_by_idx.get(idx, 0)
        if cents <= 0:
            continue
        eur = round(cents / 100.0, 2)
        allocated_cents += cents
        allocations.append({
            "symbol": cand["symbol"],
            "pair": cand["pair"],
            "venue": cand["venue"],
            "eur": eur,
            "share_pct": round(eur / budget * 100.0, 2),
            "min_quote_eur": round(cand["min_quote_eur"], 2),
            "spread_bps": cand["spread_bps"],
            "score": cand["score"],
            "ml_qualified": cand["ml_qualified"],
            "champion": cand["champion"],
            "reason": cand["reason"],
        })

    allocated_eur = round(allocated_cents / 100.0, 2)
    unallocated_eur = round(max(0, deployable_cents - allocated_cents) / 100.0, 2)
    return {
        "budget_eur": budget,
        "reserve_eur": reserve_eur,
        "deployable_eur": deployable_eur,
        "allocated_eur": allocated_eur,
        "unallocated_eur": unallocated_eur,
        "max_coin_share": max_coin_ratio,
        "reserve_share": reserve_ratio,
        "eligible_count": eligible_count,
        "allocations": allocations,
    }
