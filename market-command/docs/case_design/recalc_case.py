"""Manual recomputation of the numbers of the fictional "Three companies" case (2026-12-01).

Not product code and not the EV reference: only a check of the arithmetic in the tables of
THREE_COMPANIES.md and CASE_PACK.md. Run: python -I recalc_case.py
Market numbers (siat 1329) are taken from data/tidy/siat_1329_20261125.csv and typed in here by hand.
"""
from decimal import Decimal as D, getcontext

getcontext().prec = 28
TOL_A1 = D("0.095")  # 0.10 - 0.005


def pct(x):
    return f"{x:.6f}"


def main():
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    print("== Company prices [case]")
    for name, p0, p1 in [("A", 5800, 6380), ("B", 6250, 6850), ("C", 5750, 6348)]:
        print(name, p0, "->", p1, pct(D(p1) / D(p0) - 1))

    print("== Market [siat 1329, Oct 2025 -> Oct 2026]")
    for name, a, b in [("bread", "6282.9", "6403.2"), ("flour", "6800.8", "7019.1"), ("wheat", "3388.3", "3855.7")]:
        print(name, pct(D(b) / D(a) - 1))

    print("== A: cost breakdown (A-D1 self and A-D3 independent, same items)")
    s0 = {"flour": 3240, "energy": 600, "labor": 700, "pack": 260, "rent": 200}
    s1 = {"flour": 3645, "energy": 720, "labor": 742, "pack": 273, "rent": 200}
    c0, c1 = sum(s0.values()), sum(s1.values())
    assert (c0, c1) == (5000, 5580)
    assert D("0.675") * 4800 == 3240 and D("0.675") * 5400 == 3645
    b = D(0)
    for k in s0:
        share = D(s0[k]) / D(c0)
        change = D(s1[k]) / D(s0[k]) - 1
        b += share * change
        print(f"  {k}: share {share} change {change} -> {share * change}")
    print("  sum of shares", sum(D(v) / D(c0) for v in s0.values()))
    print("  A-C1 B =", b, ">= 0.095:", b >= TOL_A1)
    assert b == D("0.116") and b >= TOL_A1
    print("  A-D3 price:", c0 + 800, c1 + 800)
    assert (c0 + 800, c1 + 800) == (5800, 6380)
    margin_const = D(c0) / D(5800) * (D(c1) / D(c0) - 1)
    print("  cross-check with the markup fixed in sums:", margin_const)
    flour_only = D(s0["flour"]) / D(c0) * (D(s1["flour"]) / D(s0["flour"]) - 1)
    print("  trap 'flour alone':", flour_only, ">= 0.095:", flour_only >= TOL_A1)
    assert flour_only == D("0.081")

    print("== A-C2: A-D2 invoice_series, weighted price")
    p0 = D(216 * 4800) / 216
    p1 = D(216 * 5400) / 216
    x = p1 / p0 - 1
    print("  amounts, thousand UZS:", 216 * 4800, 216 * 5400, "x =", x, "|x-0.125| =", abs(x - D("0.125")))
    assert x == D("0.125")

    print("== B-C1: B-D1 delivery_log, sum_qty")
    x = D(368) / D(400) - 1
    print("  x =", x, "|x+0.30| =", abs(x + D("0.30")), "> 0.05:", abs(x + D("0.30")) > D("0.05"))
    print("  August (not the stated month):", D(260) / D(390) - 1)

    print("== B-C2: B-D2 invoice_series, weighted price")
    p1 = (D(368) * 5060 + D(32) * 5800) / (368 + 32)
    p0 = D(400 * 4600) / 400
    x = p1 / p0 - 1
    print("  P(2026-10) =", p1, "x =", x, "|x-0.11| =", abs(x - D("0.11")))
    assert abs(x - D("0.11")) <= D("0.005")
    unweighted = (D(5060) + D(5800)) / 2 / p0 - 1
    print("  unweighted (forbidden):", unweighted)
    print("  amounts, thousand UZS:", 400 * 4600, 368 * 5060, 32 * 5800, 400 * 4600 + 368 * 5060 + 32 * 5800)

    print("== C")
    print("  Jan->Oct 2026 (a different period):", D(655) / D(610) - 1)


if __name__ == "__main__":
    main()
